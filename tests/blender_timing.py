"""Headless Blender test: clips at different frame rates keep their timing through the build and the glTF export.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_timing.py -- OUT_FOLDER

One synthetic scene holds skeletal clips at 30, 60, 15 and 25 fps and a camera clip at 30 fps, and three clips with
an interior peak off the 30 Hz grid (tests/timing_check.py): a 25 fps pulse, a 24 fps clip and an NTSC clip at
30000/1001 fps. It is built twice: in a factory scene (24 fps) and in a scene at 30 / 1.001 fps (NTSC, fps_base not
1). Each time the suite checks the Blender keys (source seconds on Blender's clock) and the exported GLB's sampler
times and values: first and last times, intermediate keys, every key of a clip that changes every frame, each clip's
duration (Godot takes the last key's time as the animation's length) and the source rate in the animation's extras.
Then it writes the export's timing evidence (each clip's source rate and key times, bound to the GLB's SHA-256) and
runs tests/timing_check.py over the GLB and the evidence: every clip's keys on its own frame grid, in order and at the
source times, and each peak in place. Four must-fail controls follow, each refused by its own guard: the same scene
exported with the 25 fps peak flattened in the source (peak), a key moved off its grid and keys swapped out of order
in the exported bytes (timestamps), and the evidence of one export checked against another export (digest). Fails
(exit 1) on the first wrong value. Writes OUT_FOLDER/timing-*.glb and OUT_FOLDER/timing-*.timing.json; the tampered
bytes of the controls stay in memory.
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bpy  # noqa: E402

import glb  # noqa: E402
import timing_check  # noqa: E402
from spindle.core import build, export  # noqa: E402

checks = 0
TOLERANCE = 1e-5  # seconds; glTF stores times as 32-bit floats


def check(condition, text):
    global checks
    if not condition:
        raise AssertionError(text)
    checks += 1


def close(a, b, tol=1e-4):
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def translation(x, y, z):
    return [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z], [0, 0, 0, 1]]


QUARTER = [math.cos(math.pi / 4), 0, 0, math.sin(math.pi / 4)]  # 90 degrees about z, (w, x, y, z)

# Each clip: its source rate, and what the GLB must hold (first and last time, and source keys as seconds -> value).
CLIPS = {
    "sway30": {"fps": 30, "start": 0.0, "end": 1.0},
    "jitter60": {"fps": 60, "start": 0.0, "end": 1.0},
    "turn15": {"fps": 15, "start": 0.0, "end": 1.0},
    "late25": {"fps": 25, "start": 0.2, "end": 1.2},
    "dolly30": {"fps": 30, "start": 0.0, "end": 1.0},
    # The interior-peak clips (tests/timing_check.py): their peaks fall between points of Godot's default 30 Hz grid.
    "pulse25": {"fps": 25, "start": 0.0, "end": 1.0},
    "film24": {"fps": 24, "start": 0.0, "end": 1.0},
    "ntsc30": {"fps": 30000 / 1001, "start": 0.0, "end": 1.001},
}
SKELETAL = ("sway30", "jitter60", "turn15", "late25", "pulse25", "film24", "ntsc30")


def scene(flatten=()):
    """Y-up, so the glTF values equal the source values: rest frames are identity rotations. A peak clip named in
    flatten loses its peak in the source (timing_check.peak_animations)."""
    return {
        "schema": "spindle/scene", "version": 1, "name": "timing", "units": {"up": "Y", "scale": 1.0},
        "skeletons": [{"name": "chain", "bones": [
            {"name": "root", "parent": None, "matrix": translation(0, 0, 0), "length": 1.0},
            {"name": "arm", "parent": 0, "matrix": translation(0, 1, 0), "length": 1.0}]}],
        "animations": [
            # Sparse keys: the key at frame 12 (0.4 s) is the clip's peak.
            {"name": "sway30", "skeleton": 0, "fps": 30, "tracks": [
                {"bone": "root", "frames": [0, 12, 30], "location": [[0, 0, 0], [5, 0, 0], [2, 0, 0]]}]},
            # A value that changes every source frame: every key must survive, at its own time.
            {"name": "jitter60", "skeleton": 0, "fps": 60, "tracks": [
                {"bone": "root", "frames": list(range(61)), "location": [[f % 2, 0, 0] for f in range(61)]}]},
            # The R&C pair rule's kind of rate: a quarter turn at frame 5 (1/3 s).
            {"name": "turn15", "skeleton": 0, "fps": 15, "tracks": [
                {"bone": "arm", "frames": [0, 5, 15], "rotation": [[1, 0, 0, 0], QUARTER, [1, 0, 0, 0]]}]},
            # A rate that divides none of the others, starting after 0: frames 5 to 30 are 0.2 s to 1.2 s.
            {"name": "late25", "skeleton": 0, "fps": 25, "tracks": [
                {"bone": "arm", "frames": [5, 30], "scale": [[1, 1, 1], [2, 2, 2]]}]},
            {"name": "dolly30", "object": 1, "fps": 30, "tracks": [
                {"frames": [0, 9, 30], "location": [[0, 1, 5], [1, 1, 5], [3, 1, 5]]}]},
        ] + timing_check.peak_animations(flatten),
        "objects": [
            {"name": "rig", "skeleton": 0},
            {"name": "cam", "camera": {"yfov": 0.8}, "translation": [0, 1, 5]},
        ],
    }


# Source keys to find in the GLB: clip -> (node, glTF path, [(seconds, value)]). glTF quaternions are (x, y, z, w).
KEYS = {
    "sway30": ("root", "translation", [(0.0, (0, 0, 0)), (0.4, (5, 0, 0)), (1.0, (2, 0, 0))]),
    "jitter60": ("root", "translation", [(f / 60, (f % 2, 0, 0)) for f in range(61)]),
    "turn15": ("arm", "rotation", [(0.0, (0, 0, 0, 1)), (1 / 3, (0, 0, QUARTER[3], QUARTER[0])),
                                   (1.0, (0, 0, 0, 1))]),
    "late25": ("arm", "scale", [(0.2, (1, 1, 1)), (1.2, (2, 2, 2))]),
    "dolly30": ("cam", "translation", [(0.0, (0, 1, 5)), (0.3, (1, 1, 5)), (1.0, (3, 1, 5))]),
    "pulse25": ("root", "translation", [(0.0, (0, 0, 0)), (0.04, (1, 0, 0)), (0.12, (0, 0, 0)), (1.0, (0.5, 0, 0))]),
    "film24": ("root", "translation", [(0.0, (0, 0, 0)), (7 / 24, (0, 3, 0)), (1.0, (0, 1, 0))]),
    "ntsc30": ("root", "translation", [(0.0, (0, 0, 0)), (13 * 1001 / 30000, (0, 0, 2)), (1.001, (0, 0, 1))]),
}


def value_at(times, values, seconds):
    """The sampler's value at exactly this time, or None when no key sits there."""
    for t, v in zip(times, values):
        if abs(t[0] - seconds) <= TOLERANCE:
            return v
    return None


def same_rotation(a, b):
    return close(a, b) or close(a, [-x for x in b])


def run(label, fps, fps_base):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    render = bpy.context.scene.render
    render.fps, render.fps_base = fps, fps_base
    rate = fps / fps_base
    collection = build.build(scene(), out)

    # Blender: each source key sits at its source time on Blender's own clock, so the timeline plays it at speed.
    action = bpy.data.actions["sway30"]
    frames = sorted({round(k.co[0], 4) for c in action.fcurves for k in c.keyframe_points}) \
        if hasattr(action, "fcurves") and action.fcurves else None
    if frames is None:  # Blender 5: keys live in the action's channelbags
        frames = sorted({round(k.co[0], 4) for layer in action.layers for strip in layer.strips
                         for bag in strip.channelbags for c in bag.fcurves for k in c.keyframe_points})
    want = [round(s * rate, 4) for s in (0.0, 0.4, 1.0)]
    check(close(frames, want, 1e-3), f"{label}: sway30 keys at Blender frames {frames}, expected {want}")
    check(action["spindle_fps"] == 30, f"{label}: spindle_fps kept on the action")

    path = os.path.join(out, f"timing-{label}.glb")
    export.export_gltf(path, collection, export_cameras=True)
    doc, binary = glb.load(path)
    names = [n.get("name") for n in doc["nodes"]]
    animations = {a["name"]: a for a in doc.get("animations", [])}
    check(set(animations) == set(CLIPS), f"{label}: animations {sorted(animations)}")
    for name, clip in CLIPS.items():
        anim = animations[name]
        inputs = [glb.accessor(doc, binary, s["input"]) for s in anim["samplers"]]
        first = min(t[0][0] for t in inputs)
        last = max(t[-1][0] for t in inputs)
        # Godot's animation length is the last key's time; the clip runs from its first to its last source key.
        check(abs(first - clip["start"]) <= TOLERANCE, f"{label}: {name} starts at {first:.6f} s, "
              f"expected {clip['start']:.6f} s")
        check(abs(last - clip["end"]) <= TOLERANCE, f"{label}: {name} ends at {last:.6f} s, "
              f"expected {clip['end']:.6f} s")
        check(abs((last - first) - (clip["end"] - clip["start"])) <= TOLERANCE,
              f"{label}: {name} lasts {last - first:.6f} s at {clip['fps']} fps")
        # The source rate rides along for the port's import step (Godot resamples at its own import FPS).
        check(anim.get("extras", {}).get("spindle_fps") == clip["fps"], f"{label}: {name} extras {anim.get('extras')}")
        node, path_name, keys = KEYS[name]
        channel = next((c for c in anim["channels"] if names[c["target"]["node"]] == node
                        and c["target"]["path"] == path_name), None)
        check(channel is not None, f"{label}: {name} animates {node} {path_name}")
        sampler = anim["samplers"][channel["sampler"]]
        times = glb.accessor(doc, binary, sampler["input"])
        values = glb.accessor(doc, binary, sampler["output"])
        # LINEAR: straight between source keys. Blender's default Bezier keys would export as cubic splines with
        # eased segments the source never had.
        check(sampler.get("interpolation", "LINEAR") == "LINEAR", f"{label}: {name} sampler is LINEAR")
        for seconds, expected in keys:
            got = value_at(times, values, seconds)
            check(got is not None, f"{label}: {name} has a key at {seconds:.6f} s "
                  f"(times {[round(t[0], 6) for t in times][:8]}...)")
            ok = same_rotation(got, expected) if path_name == "rotation" else close(got, expected)
            check(ok, f"{label}: {name} at {seconds:.6f} s is {got}, expected {expected}")
    # Every skeletal clip poses the whole skeleton: bones and paths a clip doesn't key hold their rest values.
    for name in SKELETAL:
        paths = {(names[c["target"]["node"]], c["target"]["path"]) for c in animations[name]["channels"]}
        check(paths == {(b, p) for b in ("root", "arm") for p in ("translation", "rotation", "scale")},
              f"{label}: {name} channels {sorted(paths)}")
    rest = next(c for c in animations["sway30"]["channels"]
                if names[c["target"]["node"]] == "arm" and c["target"]["path"] == "translation")
    held = glb.accessor(doc, binary, animations["sway30"]["samplers"][rest["sampler"]]["output"])
    check(all(close(v, (0, 1, 0)) for v in held), f"{label}: sway30 holds arm at its rest translation ({held})")
    jitter = animations["jitter60"]
    rows = [glb.accessor(doc, binary, s["input"]) for s in jitter["samplers"]]
    check(max(len(r) for r in rows) == 61, f"{label}: jitter60 keeps all 61 keys ({[len(r) for r in rows]})")
    walk = [t[0] for t in glb.accessor(doc, binary, animations["turn15"]["samplers"][0]["input"])]
    check(abs((walk[1] - walk[0]) - 1 / 3) <= TOLERANCE, f"{label}: turn15 key interval {walk[1] - walk[0]:.6f} s")
    rates = ", ".join(f"{n} at {c['fps']:g} fps" for n, c in CLIPS.items())
    print(f"{label}: scene at {rate:.4f} fps; {rates}: ok")
    evidence_checks(label, path)
    flattened_control(label, fps, fps_base)


def plan():
    """The source schedule of every clip in the scene, each on the channel KEYS names."""
    return timing_check.schedule(scene()["animations"], {name: KEYS[name][:2] for name in CLIPS})


def evidence_checks(label, path):
    """The export's timing evidence beside the GLB, checked with the GLB; then the controls that need no new export."""
    with open(path, "rb") as stream:
        data = stream.read()
    report = timing_check.evidence(data, plan())
    with open(path[:-len(".glb")] + ".timing.json", "w", encoding="utf-8") as stream:
        stream.write(timing_check.dumps(report))
    result = timing_check.check(data, report, plan())
    check(result["ok"], timing_check.report_text(result, label))
    print(timing_check.report_text(result, label) + f" over {len(report['clips'])} clips")
    # Bad timestamps in the exported bytes, each with evidence made fresh for those bytes: refused by timestamps.
    off = timing_check.rewrite(data, "pulse25", "root", "translation", "input", lambda rows: rows[:-1] + [[0.99]])
    rejected(label, "a key off the 25 fps grid", off, timing_check.evidence(off, plan()), "timestamps",
             "pulse25: key at 0.990000 s is off the 25 fps grid")
    swapped = timing_check.rewrite(data, "film24", "root", "translation", "input",
                                   lambda rows: rows[:-2] + [rows[-1], rows[-2]])
    rejected(label, "keys out of order", swapped, timing_check.evidence(swapped, plan()), "timestamps",
             "film24: key 2 at 0.291667 s is out of order")


def rejected(label, what, data, report, guard, text):
    """A control: refused, by guard alone, with a problem naming text; the stages after its own not evaluated."""
    result = timing_check.check(data, report, plan())
    problems = " ".join(result["failed"].get(guard, []))
    check(not result["ok"] and sorted(result["failed"]) == [guard] and text in problems,
          f"{label}: {what} should be refused by {guard}:\n" + timing_check.report_text(result, label))
    stages = [s for s, guards in timing_check.STAGES]
    own = next(s for s, guards in timing_check.STAGES if guard in guards)
    later = stages[stages.index(own) + 1:]
    check(all(result["stages"][s] == "not evaluated" for s in later), f"{label}: {what}: {result['stages']}")
    print(f"{label}: control {what}: refused by {guard} ({text})")


def flattened_control(label, fps, fps_base):
    """The same scene with the 25 fps peak flattened in the source, built and exported for real: its evidence is
    fresh and its times are right, so only peak refuses it. The evidence of the good export, checked against these
    bytes, is refused by digest (a stale report)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    render = bpy.context.scene.render
    render.fps, render.fps_base = fps, fps_base
    collection = build.build(scene(flatten=("pulse25",)), out)
    path = os.path.join(out, f"timing-{label}-flat.glb")
    export.export_gltf(path, collection, export_cameras=True)
    with open(path, "rb") as stream:
        data = stream.read()
    rejected(label, "a flattened source peak", data, timing_check.evidence(data, plan()), "peak",
             "pulse25: the peak at 0.040000 s is 0, expected 1")
    with open(os.path.join(out, f"timing-{label}.timing.json"), encoding="utf-8") as stream:
        stale = json.load(stream)
    rejected(label, "a stale report", data, stale, "digest", "stale report")


out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "local", "timing")
os.makedirs(out, exist_ok=True)
print("Blender", bpy.app.version_string)
run("24fps", 24, 1.0)
run("ntsc", 30, 1.001)
print(f"blender clip timing: PASS ({checks} checks)")
