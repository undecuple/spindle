"""Headless Blender test: a two-joint skin through the build and the glTF export, against an independent scalar
reference (tests/skin_check.py).

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_skin.py -- OUT_FOLDER

Builds skin_check's rig (a parent joint away from the origin, a child turned 90 degrees, vertices on each joint and
one at 50/50, one clip keying a bind, a midpoint and an endpoint pose), exports OUT_FOLDER/skin.glb, reads it back
and runs every stage of the check: the skin's joints, their parents and order, joint indices, weights and palette;
each joint's rest times its inverse bind matrix against the identity; and the vertex positions at the three sampled
poses against the reference. Then each control (a copy of the export with one fault: a swapped palette, a transposed
matrix, an invalid joint index, zero or halved weights, a second skeleton bound by mistake, a child joint before its
parent) must be rejected by its own guard before any pose is evaluated. The controls stay in memory: they are not
valid glTF and are never written. Fails (exit 1) on the first wrong result.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bpy  # noqa: E402

import glb  # noqa: E402
import skin_check  # noqa: E402
from spindle.core import build, export  # noqa: E402

checks = 0


def check(condition, text):
    global checks
    if not condition:
        raise AssertionError(text)
    checks += 1


out = sys.argv[sys.argv.index("--") + 1]
os.makedirs(out, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
collection = build.build(skin_check.scene())
path = os.path.join(out, "skin.glb")
export.export_gltf(path, collection)
doc, binary = glb.load(path)

result = skin_check.check(skin_check.gltf_view(doc, binary))
for line in skin_check.report(result, "skin.glb"):
    print(line)
check(result["ok"], "skin.glb: the export fails the two-joint skin check (lines above)")
check(sorted(result["pose_error"]) == ["bind", "end", "mid"], f"skin.glb: poses checked {sorted(result['pose_error'])}")

for name, (make, guard) in skin_check.CONTROLS.items():
    calls = []
    view = skin_check.gltf_view(*make(doc, binary))
    pose = view["pose"]
    view["pose"] = lambda n, pose=pose: calls.append(n) or pose(n)
    rejected = skin_check.check(view)
    print(f"control {name}: rejected by {sorted(rejected['failed'])}, stages {rejected['stages']}")
    check(not rejected["ok"] and sorted(rejected["failed"]) == [guard],
          f"control {name}: expected a rejection by {guard} alone, got {skin_check.report(rejected, name)}")
    check(rejected["stages"]["pose"] == "not evaluated" and not calls,
          f"control {name}: a pose was evaluated after a failed invariant ({calls})")

print(f"blender_skin: PASS ({checks} checks, {len(skin_check.CONTROLS)} controls rejected)")
