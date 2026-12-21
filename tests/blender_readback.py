"""Headless Blender test of the read-back's clip checks (spindle/core/readback.py).

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_readback.py -- OUT_FOLDER

The builder leaves every clip on a muted NLA track with no active action, so a scene as built plays nothing. The
read-back must play each clip (action and slot) on its own at its key frames and range, report a broken pose with
the clip and frame, and leave the active action, the NLA state, the animated values and the scene frame as they
were, also when a check raises. Synthetic scenes only; fails (exit 1) on the first wrong result.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import bpy  # noqa: E402

from spindle.core import build, readback  # noqa: E402

checks = 0
FAR = 200000.0  # twice the read-back's limit


def check(condition, text):
    global checks
    if not condition:
        raise AssertionError(text)
    checks += 1


def ident(x=0.0, y=0.0, z=0.0):
    return [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z], [0, 0, 0, 1]]


def scene(broken):
    """An empty with two clips of different lengths and a two-bone rig with two clips. With broken, the long
    object clip jumps FAR away at frame 13 only (outside the short clip's frames 1-5, and not its middle frame),
    and the rig's second clip scales both bones by 1e30 at frame 7 only, so the child's pose overflows."""
    spike = FAR if broken else 1.0
    huge = 1e30 if broken else 1.0
    return {
        "schema": "spindle/scene", "version": 1, "name": "clips", "units": {"up": "Y", "scale": 1.0},
        "skeletons": [{"name": "chain", "bones": [
            {"name": "root", "parent": None, "matrix": ident(), "length": 1.0},
            {"name": "arm", "parent": 0, "matrix": ident(0, 1, 0), "length": 1.0}]}],
        "animations": [
            {"name": "short", "object": 0, "fps": 24, "tracks": [
                {"frames": [1, 3, 5], "location": [[0, 0, 0], [1, 0, 0], [0, 0, 0]]}]},
            {"name": "long", "object": 0, "fps": 24, "tracks": [
                {"frames": [1, 12, 13, 14, 21],
                 "location": [[0, 0, 0], [0, 0, 0], [spike, 0, 0], [0, 0, 0], [2, 0, 0]]}]},
            {"name": "idle", "skeleton": 0, "fps": 24, "tracks": [
                {"bone": "arm", "frames": [1, 9], "location": [[0, 0, 0], [0, 0.5, 0]]}]},
            {"name": "stretch", "skeleton": 0, "fps": 24, "tracks": [
                {"bone": "root", "frames": [1, 6, 7, 8, 30],
                 "scale": [[1, 1, 1], [1, 1, 1], [huge] * 3, [1, 1, 1], [1, 1, 1]]},
                {"bone": "arm", "frames": [1, 6, 7, 8, 30],
                 "scale": [[1, 1, 1], [1, 1, 1], [huge] * 3, [1, 1, 1], [1, 1, 1]]}]},
        ],
        "objects": [{"name": "mover"}, {"name": "rig", "skeleton": 0}],
    }


def fresh(broken):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 24, 1.0
    collection = build.build(scene(broken), out)
    return bpy.context.scene, {o.name: o for o in collection.all_objects}


def vector(value):
    return tuple(round(x, 6) for x in value)


def state(scn):
    """Everything the read-back may touch: the frame, each object's animation settings, NLA tracks, strips and
    animated values."""
    result = {"frame": (scn.frame_current, round(scn.frame_subframe, 6))}
    for obj in scn.objects:
        data = obj.animation_data
        if data is None:
            continue
        entry = {name: getattr(data, name) for name in (
            "use_nla", "action_blend_type", "action_influence", "action_extrapolation", "action_slot_handle",
            "last_slot_identifier", "use_tweak_mode")}
        entry["action"] = data.action.name if data.action else None
        entry["tracks"] = [(t.name, t.mute, t.is_solo, [(s.name, s.action.name, s.mute) for s in t.strips])
                           for t in data.nla_tracks]
        entry["basis"] = tuple(vector(row) for row in obj.matrix_basis)
        if obj.type == "ARMATURE":
            entry["pose"] = {p.name: (vector(p.location), vector(p.rotation_quaternion), vector(p.scale))
                             for p in obj.pose.bones}
        result[obj.name] = entry
    return result


out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "local", "readback")
os.makedirs(out, exist_ok=True)
EXPECTED = ["animation mover: clip long: broken transform at frame 13",
            "animation rig: clip stretch: broken bone pose at frame 7"]

# 1. As built: no clip active and every track muted. Each broken pose is found, in its clip, at its frame only.
scn, objects = fresh(broken=True)
check(objects["mover"].animation_data.action is None, "the builder leaves no active action")
check(all(t.mute for t in objects["mover"].animation_data.nla_tracks), "the builder mutes the NLA tracks")
before = state(scn)
problems = readback.verify(scn)
check(problems == EXPECTED, f"broken clips as built: {problems}")
check(state(scn) == before, f"state after read-back:\n{state(scn)}\nbefore:\n{before}")

# 2. Another state: a clip active, a track playing, a frame between keys. Same problems, state kept exactly.
mover = objects["mover"].animation_data
mover.action = bpy.data.actions["short"]
mover.nla_tracks["long"].mute = False
mover.action_influence = 0.5
objects["rig"].animation_data.nla_tracks["idle"].mute = False
scn.frame_set(3, subframe=0.25)
before = state(scn)
problems = readback.verify(scn)
check(problems == EXPECTED, f"broken clips with an active action: {problems}")
check(state(scn) == before, f"state after read-back:\n{state(scn)}\nbefore:\n{before}")

# 3. A check that raises part-way: the error comes through and the state is still restored.
real, calls = readback._check_pose, []


def planted(*args):
    calls.append(args)
    if len(calls) == 3:
        raise RuntimeError("planted failure")
    return real(*args)


readback._check_pose = planted
try:
    readback.verify(scn)
    check(False, "the planted failure didn't raise")
except RuntimeError as error:
    check(str(error) == "planted failure", f"unexpected error: {error}")
finally:
    readback._check_pose = real
check(len(calls) == 3, f"planted failure ran {len(calls)} checks")
check(state(scn) == before, f"state after a failed read-back:\n{state(scn)}\nbefore:\n{before}")

# 4. One action, two slots (Blender 4.4+): each object plays only its own slot; only the broken slot is reported.
if hasattr(bpy.types, "ActionSlot"):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scn = bpy.context.scene
    pair = [bpy.data.objects.new(name, None) for name in ("left", "right")]
    action = bpy.data.actions.new("shared")
    for obj, far in zip(pair, (1.0, FAR)):
        scn.collection.objects.link(obj)
        data = obj.animation_data_create()
        data.action = action
        if data.action_slot is None:
            data.action_slot = action.slots.new(id_type="OBJECT", name=obj.name)
        for frame, x in ((1, 0.0), (2, far), (3, 0.0), (9, 0.0)):
            obj.location.x = x
            obj.keyframe_insert("location", frame=frame)
        obj.location.x = 0.0
        slot = data.action_slot
        data.action = None
        track = data.nla_tracks.new()
        strip = track.strips.new("shared", 1, action)
        strip.action_slot = slot
        track.mute = True
    check(len(action.slots) == 2, f"shared action slots: {len(action.slots)}")
    before = state(scn)
    problems = readback.verify(scn)
    check(problems == ["animation right: clip shared (slot right): broken transform at frame 2"],
          f"slotted clips: {problems}")
    check(state(scn) == before, f"state after slotted read-back:\n{state(scn)}\nbefore:\n{before}")

# 5. The same scene with valid clips only passes.
scn, objects = fresh(broken=False)
before = state(scn)
problems = readback.verify(scn)
check(problems == [], f"valid clips: {problems}")
check(state(scn) == before, "state after a clean read-back")

print(f"readback clips: {checks} checks passed")
