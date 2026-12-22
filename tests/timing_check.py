"""Clip timing evidence for an exported GLB, and the check that reads it (standard library only).

Godot 4.7 resamples every imported clip at one rate, 30 Hz by default (docs/core.md, Clip timing). A clip whose key
sits between two points of that grid loses the key's value: a 25 fps pulse peaking at 0.04 s comes out at about
0.83 of its height. Spindle's part is to prove that the GLB it exports still holds every source key at its exact
time and value, so an importer can choose a rate that keeps them. This file holds that proof for the timing suite.

Three things meet here:
- the source schedule (schedule()): each clip's source rate as an exact fraction (30000/1001 is never rounded to 30)
  and its key times, frame / rate, worked out from the source scene, never from the export;
- the evidence (evidence()): a small report listing each clip's source rate and key times, bound to the SHA-256 of
  the final GLB bytes. tests/blender_timing.py writes it beside the GLB of each scene clock (OUT/timing-*.timing.json). It is
  test-only: Spindle's export writes no such file;
- PEAKS: independent expectations for the clips that carry an interior peak (time, channel component and value),
  written here as constants and never read from the scene or the export.

check(glb_bytes, report, schedule, peaks) runs three guards in stages and stops at the first stage that fails:
1. evidence: digest (the report's schema and version, and its glb_sha256 is the SHA-256 of these exact bytes);
2. times: timestamps (the report's rate and times are the source schedule's; the GLB's key times of each scheduled
   channel are finite, non-negative and strictly increasing, sit on the clip's own frame grid, counted from 0 s, and
   are the report's times);
3. pose: peak (the key at each peak's time is interior, holds the expected value and is higher than both
   neighbouring keys in that component).
So a stale report is refused before any time is read, and no peak is judged on keys whose times are wrong.

TOLERANCE is the timing suite's (glTF stores times as 32-bit floats). VALUE_TOLERANCE is the suite's value tolerance.
"""
import hashlib
import json
import math
import struct
from fractions import Fraction

import glb

TOLERANCE = 1e-5        # seconds
VALUE_TOLERANCE = 1e-4  # in the channel's own units
BAKE_HZ = 30            # Godot 4.7's default import resampling rate
SCHEMA = "spindle-test/timing-evidence"
VERSION = 1
STAGES = (("evidence", ("digest",)), ("times", ("timestamps",)), ("pose", ("peak",)))
GUARDS = tuple(g for _, guards in STAGES for g in guards)

# The interior-peak clips: one root translation track each, at a rate other than 30 fps. Frames count at the clip's
# own rate; every peak is an interior key that is not on the 30 Hz grid.
PEAK_SCENE = {
    "pulse25": {"fps": Fraction(25), "frames": [0, 1, 3, 25],
                "location": [[0, 0, 0], [1, 0, 0], [0, 0, 0], [0.5, 0, 0]]},
    "film24": {"fps": Fraction(24), "frames": [0, 7, 24],
               "location": [[0, 0, 0], [0, 3, 0], [0, 1, 0]]},
    "ntsc30": {"fps": Fraction(30000, 1001), "frames": [0, 13, 30],
               "location": [[0, 0, 0], [0, 0, 2], [0, 0, 1]]},
}
PEAK_TARGET = ("root", "translation")

# Independent expectations: the peak's time in seconds, the component that peaks and its value.
PEAKS = {
    "pulse25": {"time": Fraction(1, 25), "component": 0, "value": 1.0},
    "film24": {"time": Fraction(7, 24), "component": 1, "value": 3.0},
    "ntsc30": {"time": Fraction(13 * 1001, 30000), "component": 2, "value": 2.0},
}


def rate(fps):
    """A clip's rate as an exact fraction: 30000/1001 stays 30000/1001 (the scene stores it as a float)."""
    return Fraction(fps).limit_denominator(10000)


def peak_animations(flatten=()):
    """The interior-peak clips as neutral-scene animations on skeleton 0. A clip named in flatten has its peak key's
    value set to its neighbours' value (both are equal), so the source has no peak left."""
    animations = []
    for name, clip in PEAK_SCENE.items():
        location = [list(v) for v in clip["location"]]
        if name in flatten:
            k = clip["frames"].index(PEAKS[name]["time"] * clip["fps"])
            c = PEAKS[name]["component"]
            assert location[k - 1][c] == location[k + 1][c], name
            location[k][c] = location[k - 1][c]
        animations.append({"name": name, "skeleton": 0, "fps": float(clip["fps"]), "tracks": [
            {"bone": "root", "frames": list(clip["frames"]), "location": location}]})
    return animations


def schedule(animations, targets):
    """The source schedule: clip -> {"fps": Fraction, "node", "path", "times": [Fraction seconds]}. targets maps a
    clip's name to the (node, glTF path) its scheduled channel animates; its frames are the union of its tracks'."""
    out = {}
    for anim in animations:
        if anim["name"] not in targets:
            continue
        fps = rate(anim.get("fps", 30))
        frames = sorted({Fraction(f) for track in anim["tracks"] for f in track["frames"]})
        node, path = targets[anim["name"]]
        out[anim["name"]] = {"fps": fps, "node": node, "path": path, "times": [f / fps for f in frames]}
    return out


def peak_schedule():
    return schedule(peak_animations(), {name: PEAK_TARGET for name in PEAK_SCENE})


def evidence(glb_bytes, plan):
    """The evidence report for one exported GLB: each scheduled clip's source rate and key times, bound to the
    SHA-256 of the GLB's final bytes."""
    return {"schema": SCHEMA, "version": VERSION, "glb_sha256": hashlib.sha256(glb_bytes).hexdigest(),
            "tolerance_s": TOLERANCE,
            "clips": {name: {"fps": [clip["fps"].numerator, clip["fps"].denominator], "node": clip["node"],
                             "path": clip["path"], "times": [float(t) for t in clip["times"]]}
                      for name, clip in sorted(plan.items())}}


def dumps(report):
    return json.dumps(report, indent=1, sort_keys=True) + "\n"


# GLB bytes: reading, writing and rewriting one accessor.

def unpack(glb_bytes):
    """(json document, binary chunk) of GLB bytes."""
    return glb.parse(glb_bytes)


def pack(doc, binary):
    """GLB bytes of a document and its binary chunk (both chunks padded to 4 bytes)."""
    text = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    data = bytes(binary) + b"\0" * (-len(binary) % 4)
    chunks = struct.pack("<I4s", len(text), b"JSON") + text
    if data:
        chunks += struct.pack("<I4s", len(data), b"BIN\x00") + data
    return struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks


def channel(doc, binary, clip, node, path):
    """(times, values, interpolation) of one clip's channel on the node named node, or None when there is none."""
    names = [n.get("name") for n in doc.get("nodes", [])]
    anim = next((a for a in doc.get("animations", []) if a.get("name") == clip), None)
    if anim is None:
        return None
    found = next((c for c in anim.get("channels", []) if c["target"].get("node") is not None
                  and names[c["target"]["node"]] == node and c["target"].get("path") == path), None)
    if found is None:
        return None
    sampler = anim["samplers"][found["sampler"]]
    times = [t[0] for t in glb.accessor(doc, binary, sampler["input"])]
    values = glb.accessor(doc, binary, sampler["output"])
    return times, values, sampler.get("interpolation", "LINEAR")


def rewrite(glb_bytes, clip, node, path, which, change):
    """GLB bytes with one channel's input ("input") or output ("output") accessor rewritten: change(rows) returns the
    new rows, as many as before. For must-fail controls; the result is never written next to real exports."""
    doc, binary = unpack(glb_bytes)
    names = [n.get("name") for n in doc["nodes"]]
    anim = next(a for a in doc["animations"] if a["name"] == clip)
    found = next(c for c in anim["channels"] if names[c["target"]["node"]] == node and c["target"]["path"] == path)
    index = anim["samplers"][found["sampler"]][which]
    acc = doc["accessors"][index]
    if acc["componentType"] != 5126:
        raise ValueError("only float accessors are rewritten")
    rows = [list(r) for r in change([list(r) for r in glb.accessor(doc, binary, index)])]
    if len(rows) != acc["count"]:
        raise ValueError("a rewrite keeps the row count")
    view = doc["bufferViews"][acc["bufferView"]]
    width = glb.WIDTH[acc["type"]]
    stride = view.get("byteStride", 4 * width)
    base = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    data = bytearray(binary)
    for i, row in enumerate(rows):
        struct.pack_into(f"<{width}f", data, base + i * stride, *row)
    acc["min"] = [min(r[k] for r in rows) for k in range(width)]
    acc["max"] = [max(r[k] for r in rows) for k in range(width)]
    return pack(doc, bytes(data))


def reference_glb(flatten=(), generator="timing reference"):
    """A GLB written straight from the peak scene, without Blender: one node "root" and one LINEAR translation
    channel per clip at its source times, each animation carrying spindle_fps in its extras as Spindle's export
    does."""
    doc = {"asset": {"version": "2.0", "generator": generator}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [{"name": "root"}], "accessors": [], "bufferViews": [], "animations": []}
    data = bytearray()
    for anim in peak_animations(flatten):
        fps = rate(anim["fps"])
        track = anim["tracks"][0]
        times = [float(Fraction(f) / fps) for f in track["frames"]]
        for rows, kind in (([[t] for t in times], "SCALAR"), (track["location"], "VEC3")):
            offset = len(data)
            for row in rows:
                data += struct.pack(f"<{len(row)}f", *row)
            doc["bufferViews"].append({"buffer": 0, "byteOffset": offset, "byteLength": len(data) - offset})
            width = len(rows[0])
            acc = {"bufferView": len(doc["bufferViews"]) - 1, "componentType": 5126, "count": len(rows), "type": kind}
            if kind == "SCALAR":
                acc.update(min=[min(times)], max=[max(times)])
            doc["accessors"].append(acc)
            assert width == glb.WIDTH[kind]
        n = len(doc["accessors"])
        doc["animations"].append({"name": anim["name"], "extras": {"spindle_fps": anim["fps"]},
                                  "channels": [{"sampler": 0, "target": {"node": 0, "path": "translation"}}],
                                  "samplers": [{"input": n - 2, "output": n - 1, "interpolation": "LINEAR"}]})
    doc["buffers"] = [{"byteLength": len(data)}]
    return pack(doc, bytes(data))


# The guards. Each takes the view check() builds and returns a list of problems (empty when it passes).

def guard_digest(view):
    report, problems = view["report"], []
    if not isinstance(report, dict) or report.get("schema") != SCHEMA or report.get("version") != VERSION:
        return [f"the report is not {SCHEMA} version {VERSION}"]
    digest = hashlib.sha256(view["glb"]).hexdigest()
    if report.get("glb_sha256") != digest:
        problems.append(f"stale report: it names GLB {str(report.get('glb_sha256'))[:12]}, the GLB is {digest[:12]}")
    return problems


def _grid_error(seconds, fps):
    """How far a time sits from the nearest point of a clip's frame grid, counted from 0 s, in seconds."""
    frames = seconds * fps.numerator / fps.denominator
    return abs(frames - round(frames)) * fps.denominator / fps.numerator


def guard_timestamps(view):
    problems = []
    clips = view["report"].get("clips", {})
    for name, source in view["schedule"].items():
        fps, want = source["fps"], [float(t) for t in source["times"]]
        listed = clips.get(name)
        if listed is None:
            problems.append(f"{name}: not in the report")
            continue
        if Fraction(*listed.get("fps", [0, 1])) != fps:
            problems.append(f"{name}: the report gives {listed.get('fps')} fps, the source {fps}")
        told = listed.get("times", [])
        if len(told) != len(want) or any(abs(a - b) > TOLERANCE for a, b in zip(told, want)):
            problems.append(f"{name}: the report's times {told} are not the source's {want}")
        got = view["channels"].get(name)
        if got is None:
            problems.append(f"{name}: no {source['node']} {source['path']} channel in the GLB")
            continue
        times = got[0]
        bad = [t for t in times if not (math.isfinite(t) and t >= 0)]
        if bad:
            problems.append(f"{name}: key times {bad} are not finite and non-negative")
            continue
        for i in range(1, len(times)):
            if not times[i] > times[i - 1]:
                problems.append(f"{name}: key {i} at {times[i]:.6f} s is out of order (after {times[i - 1]:.6f} s)")
                break
        for t in times:
            off = _grid_error(t, fps)
            if off > TOLERANCE:
                problems.append(f"{name}: key at {t:.6f} s is off the {float(fps):g} fps grid by {off:.6f} s")
        if len(times) != len(told) or any(abs(a - b) > TOLERANCE for a, b in zip(times, told)):
            problems.append(f"{name}: GLB key times {[round(t, 6) for t in times]} are not the report's "
                            f"{[round(t, 6) for t in told]}")
    return problems


def guard_peak(view):
    problems = []
    for name, peak in view["peaks"].items():
        got = view["channels"].get(name)
        if got is None:
            problems.append(f"{name}: no channel holds its peak")
            continue
        times, values, _ = got
        seconds, c = float(peak["time"]), peak["component"]
        at = [i for i, t in enumerate(times) if abs(t - seconds) <= TOLERANCE]
        if len(at) != 1:
            problems.append(f"{name}: no single key at the peak's time {seconds:.6f} s")
            continue
        i = at[0]
        if i == 0 or i == len(times) - 1:
            problems.append(f"{name}: the peak's key at {seconds:.6f} s is not interior")
            continue
        value = values[i][c]
        if abs(value - peak["value"]) > VALUE_TOLERANCE:
            problems.append(f"{name}: the peak at {seconds:.6f} s is {value:g}, expected {peak['value']:g}")
        for j in (i - 1, i + 1):
            if not values[i][c] - values[j][c] > VALUE_TOLERANCE:
                problems.append(f"{name}: the key at {seconds:.6f} s ({value:g}) is no peak: the key at "
                                f"{times[j]:.6f} s holds {values[j][c]:g}")
    return problems


GUARD_FUNCTIONS = {"digest": guard_digest, "timestamps": guard_timestamps, "peak": guard_peak}


def check(glb_bytes, report, plan=None, peaks=None):
    """Check GLB bytes and their evidence report against the source schedule (plan, default the peak clips') and the
    peak expectations (peaks, default PEAKS). Returns {"ok", "failed": {guard: [problems]}, "stages": {stage: "pass",
    "fail" or "not evaluated"}}."""
    plan = peak_schedule() if plan is None else plan
    peaks = PEAKS if peaks is None else peaks
    doc, binary = unpack(glb_bytes)
    channels = {}
    for name, source in plan.items():
        got = channel(doc, binary, name, source["node"], source["path"])
        if got is not None:
            channels[name] = got
    view = {"glb": glb_bytes, "report": report, "schedule": plan, "peaks": peaks, "channels": channels}
    result = {"ok": True, "failed": {}, "stages": {}}
    failed = False
    for stage, guards in STAGES:
        if failed:
            result["stages"][stage] = "not evaluated"
            continue
        for guard in guards:
            problems = GUARD_FUNCTIONS[guard](view)
            if problems:
                result["failed"][guard] = problems
        failed = any(g in result["failed"] for g in guards)
        result["stages"][stage] = "fail" if failed else "pass"
    result["ok"] = not result["failed"]
    return result


def report_text(result, label):
    lines = [f"{label}: timing evidence " + ("PASS" if result["ok"] else "FAIL") + " ("
             + ", ".join(f"{s} {v}" for s, v in result["stages"].items()) + ")"]
    for guard, problems in result["failed"].items():
        lines += [f"  {guard}: {p}" for p in problems]
    return "\n".join(lines)


# Must-fail controls on the reference GLB: name -> (make(glb_bytes) -> (glb_bytes, report), the guard that must
# reject it). Each report is made fresh for the bytes it goes with, except the stale one.

def _fresh(glb_bytes):
    return glb_bytes, evidence(glb_bytes, peak_schedule())


def _off_grid(glb_bytes):
    # pulse25's last key moves from 1.0 s to 0.99 s: between two of its 25 fps frames.
    return _fresh(rewrite(glb_bytes, "pulse25", "root", "translation", "input",
                          lambda rows: rows[:-1] + [[0.99]]))


def _out_of_order(glb_bytes):
    # film24's last two key times swap: every time is still a source time on the grid, but out of order.
    return _fresh(rewrite(glb_bytes, "film24", "root", "translation", "input",
                          lambda rows: rows[:-2] + [rows[-1], rows[-2]]))


def _stale(glb_bytes):
    # The evidence of this export, then a later export of the same clips: the times and values are unchanged, but
    # the bytes are not the ones the report was made for.
    report = evidence(glb_bytes, peak_schedule())
    doc, binary = unpack(glb_bytes)
    doc["asset"]["generator"] = doc["asset"].get("generator", "") + " (re-exported)"
    return pack(doc, binary), report


CONTROLS = {
    "peak-flattened": (lambda glb_bytes: _fresh(reference_glb(flatten=("pulse25",))), "peak"),
    "time-off-grid": (_off_grid, "timestamps"),
    "times-out-of-order": (_out_of_order, "timestamps"),
    "report-stale": (_stale, "digest"),
}
