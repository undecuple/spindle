"""Headless Blender test of the tools: read-back checks, control groups, sidebar operators, placement editor,
and the asset change report on real exports.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_tools.py -- OUT_FOLDER

Builds the synthetic scene from tests/fixture.py and fails (exit 1) on the first wrong result.
"""
import json
import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bpy  # noqa: E402
from mathutils import Matrix  # noqa: E402

import fixture  # noqa: E402
from spindle.core import build, compare, export, placement, readback, rig, sidebar  # noqa: E402

checks = 0


def check(condition, text):
    global checks
    if not condition:
        raise AssertionError(text)
    checks += 1


out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "local", "tools")
os.makedirs(out, exist_ok=True)
with open(fixture.write(out)) as stream:
    data = json.load(stream)
bpy.ops.wm.read_factory_settings(use_empty=True)
collection = build.build(data, out)
scene = bpy.context.scene
objects = {o.name: o for o in collection.all_objects}

# Read-back: a clean build has no problems; broken data is reported.
problems = readback.verify(scene)
check(problems == [], f"clean scene problems: {problems}")
crate = objects["crate.0"].data
saved = crate.polygons[0].material_index
crate.polygons[0].material_index = 9
problems = readback.verify(scene)
check(any("crate" in p and "material slot" in p for p in problems), f"bad material index not found: {problems}")
crate.polygons[0].material_index = saved
column = objects["column"].data
x = column.vertices[3].co.x
column.vertices[3].co.x = math.nan
problems = readback.verify(scene)
check(any("non-finite" in p for p in problems), f"NaN vertex not found: {problems}")
column.vertices[3].co.x = x
group = objects["column"].vertex_groups.new(name="not_a_bone")
check(any("without bones" in p for p in readback.verify(scene)), "stray vertex group not found")
objects["column"].vertex_groups.remove(group)
check(readback.verify(scene) == [], "scene clean again after the controls were undone")

# Control groups: inner group first, counts checked, failures change nothing.
arm = objects["rig"].data
check(rig.organize_controls(arm, [("Missing", "nose", None)]) is False, "missing root refused")
check(rig.organize_controls(arm, [("Tip", "tip", 2)]) is False, "count mismatch refused")
check(len(arm.collections) == 0, "refused groups changed nothing")
check(rig.organize_controls(arm, [("Tip", "tip", 1), ("Upper", "mid", 1)]) is True, "groups assigned")
check({b.name for b in arm.collections["Tip"].bones} == {"tip"}, "Tip collection")
check({b.name for b in arm.collections["Upper"].bones} == {"mid"}, "Upper excludes the inner group")

# Sidebar: switch to a scene with a camera and back, select a bone collection in Pose Mode.
sidebar.register()
try:
    clip = bpy.data.scenes.new("Clip_A")
    camera = bpy.data.objects.new("Clip camera", bpy.data.cameras.new("Clip camera"))
    clip.collection.objects.link(camera)
    clip.camera = camera
    check(bpy.ops.spindle.change_scene(target="Clip_A") == {"FINISHED"}, "change_scene to the clip")
    check(bpy.context.scene == clip, "the clip is the window's scene")
    check(bpy.ops.spindle.change_scene(target="nope") == {"CANCELLED"}, "unknown scene refused")
    check(bpy.ops.spindle.change_scene(target=scene.name) == {"FINISHED"}, "change_scene back")
    check(bpy.context.scene == scene, "back on the built scene")
    rig_obj = objects["rig"]
    check(bpy.ops.spindle.select_controls(target=rig_obj.name, collection="Tip") == {"FINISHED"}, "select Tip")
    check(bpy.context.mode == "POSE" and bpy.context.active_object == rig_obj, "pose mode on the rig")
    check({b.name for b in rig_obj.pose.bones if b.select} == {"tip"}, "only the Tip bones selected")
    check(bpy.ops.spindle.select_controls(target=rig_obj.name, collection="Nope") == {"CANCELLED"},
          "unknown collection refused")
    check(bpy.ops.spindle.select_controls(target=rig_obj.name) == {"FINISHED"}, "plain pose")
    bpy.ops.object.mode_set(mode="OBJECT")
    check(all(cls.is_registered for cls in sidebar.CLASSES), "sidebar classes registered")
finally:
    sidebar.unregister()
check(not any(cls.is_registered for cls in sidebar.CLASSES), "sidebar classes unregistered")

# Placement editor: an untouched object writes nothing; an edited one writes its basis, keeping fourth lanes.
original = Matrix(((1, 0.25, 0), (0, 1, 0), (0, 0, 2)))  # with shear, which Euler/scale can't hold
record = bytearray(64)
for j, column_vector in enumerate(original.col):
    struct.pack_into(">3f", record, 16 * j, *column_vector)
    struct.pack_into(">f", record, 16 * j + 12, 7.0 + j)  # unrelated data in the fourth lanes
obj = bpy.data.objects.new("placed", None)
scene.collection.objects.link(obj)
obj["source_matrix"] = [v for col in original.col for v in (*col, 0.0)] + [0.0, 0.0, 0.0, 1.0]
axis = Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0)))
obj.matrix_world = (axis @ original).to_4x4()
bpy.context.view_layer.update()
before = bytes(record)
with placement.basis_editor(y_up=True) as edit:
    check(edit(record, 0, obj) is False, "untouched placement writes nothing")
    check(bytes(record) == before, "record unchanged")
    obj.matrix_world = Matrix.Rotation(0.3, 4, "Z") @ obj.matrix_world
    bpy.context.view_layer.update()
    check(edit(record, 0, obj) is True, "edited placement writes")
check(bytes(record) != before, "record changed")
check([struct.unpack_from(">f", record, 16 * j + 12)[0] for j in range(3)] == [7.0, 8.0, 9.0], "fourth lanes kept")
written = Matrix([struct.unpack_from(">3f", record, 16 * j) for j in range(3)]).transposed()
expected = axis.transposed() @ Matrix.Rotation(0.3, 3, "Z") @ axis @ original
check(all(abs(a - b) < 1e-5 for u, v in zip(written, expected) for a, b in zip(u, v)), "written basis keeps shear")
check("Spindle placement reference" not in bpy.data.objects, "reference object removed")

# Asset change report on real exports: two exports of the same scene match; a material edit is the only change.
runs = {name: os.path.join(out, "compare", name) for name in ("first", "second", "edited")}
for name in ("first", "second"):
    os.makedirs(runs[name], exist_ok=True)
    export.export_gltf(os.path.join(runs[name], "scene.glb"), collection)
report = compare.compare(runs["first"], runs["second"])
check(report["differences"] == 0 and report["unchanged"] >= 1, f"two exports of one scene differ: {report}")
bpy.data.materials["red"].node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.9
os.makedirs(runs["edited"], exist_ok=True)
export.export_gltf(os.path.join(runs["edited"], "scene.glb"), collection)
report = compare.compare(runs["first"], runs["edited"])
check([e["asset"] for e in report["changed"]] == ["scene.glb"], f"edited export not reported: {report}")
parts = report["changed"][0]["parts"]
check([(p["type"], p["name"], sorted(p.get("fields", {}))) for p in parts] == [("material", "red", ["roughness"])],
      f"edited export: expected only the red material's roughness, found {parts}")
rough = parts[0]["fields"]["roughness"]
check(abs(rough["before"] - 0.4) < 1e-6 and abs(rough["after"] - 0.9) < 1e-6, f"roughness values {rough}")

print(f"blender tools: PASS ({checks} checks)")
