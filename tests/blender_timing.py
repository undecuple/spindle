"""Headless Blender test: clips at different frame rates keep their timing through the build and the glTF export.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_timing.py -- OUT_FOLDER

One synthetic scene holds skeletal clips at 30, 60, 15 and 25 fps and a camera clip at 30 fps. It is built twice:
in a factory scene (24 fps) and in a scene at 30 / 1.001 fps (NTSC, fps_base not 1). Each time the suite checks the
Blender keys (source seconds on Blender's clock) and the exported GLB's sampler times and values: first and last
times, intermediate keys, every key of a clip that changes every frame, each clip's duration (Godot takes the
last key's time as the animation's length) and the source rate in the animation's extras. Fails (exit 1) on the
first wrong value. Writes OUT_FOLDER/timing-*.glb.
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bpy  # noqa: E402

import glb  # noqa: E402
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
}


def scene():
    """Y-up, so the glTF values equal the source values: rest frames are identity rotations."""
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
        ],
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
    for name in ("sway30", "jitter60", "turn15", "late25"):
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
    rates = ", ".join(f"{n} at {c['fps']} fps" for n, c in CLIPS.items())
    print(f"{label}: scene at {rate:.4f} fps; {rates}: ok")


out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "local", "timing")
os.makedirs(out, exist_ok=True)
print("Blender", bpy.app.version_string)
run("24fps", 24, 1.0)
run("ntsc", 30, 1.001)
print(f"blender clip timing: PASS ({checks} checks)")
