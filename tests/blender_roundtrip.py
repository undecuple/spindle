"""Headless Blender test: build the synthetic scene, export glTF for Godot, check the file, re-import it.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_roundtrip.py -- OUT_FOLDER

Fails (exit 1) on the first wrong count or value. Writes OUT_FOLDER/synthetic.glb and synthetic.blend.
"""
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

import fixture  # noqa: E402
import glb  # noqa: E402
from spindle.core import build, export, schema  # noqa: E402

checks = 0


def check(condition, text):
    global checks
    if not condition:
        raise AssertionError(text)
    checks += 1


def preview_alpha(material, alpha):
    """What the material's Blender preview gives for a texel of this alpha: the Math nodes in front of the
    Principled BSDF's Alpha, with the compared value replaced by alpha."""
    bsdf = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")

    def value(socket):
        if not socket.is_linked:
            return socket.default_value
        node = socket.links[0].from_node
        if node.type != "MATH":
            return alpha
        if node.operation in ("LESS_THAN", "GREATER_THAN"):
            limit = value(node.inputs[1])
            return float(alpha < limit if node.operation == "LESS_THAN" else alpha > limit)
        if node.operation == "SUBTRACT":
            return value(node.inputs[0]) - value(node.inputs[1])
        raise AssertionError(f"unexpected Math node {node.operation}")
    return value(bsdf.inputs["Alpha"])



def close(a, b, tol=1e-4):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "local", "roundtrip")
os.makedirs(out, exist_ok=True)
scene_path = fixture.write(out)
bpy.ops.wm.read_factory_settings(use_empty=True)
print("Blender", bpy.app.version_string)

# Build.
import json  # noqa: E402
with open(scene_path) as stream:
    data = json.load(stream)
collection = build.build(data, out)
objects = {o.name: o for o in collection.all_objects}
check(sorted(objects) == ["cam", "column", "crate.0", "crate.1", "crate.2", "rig"], f"objects {sorted(objects)}")
crate = [objects[f"crate.{i}"] for i in range(3)]
check(crate[0].data is crate[1].data, "crate.0 and crate.1 share one mesh datablock (colours kept as extras)")
check(crate[2].data is not crate[0].data, "crate.2 has its own mesh copy (instance_colors copy)")
check(len(crate[0].data.vertices) == 24 and len(crate[0].data.polygons) == 6, "crate topology")
check([m.name for m in crate[0].data.materials] == ["checker", "red", "cutout", "cutout_gt", "glow"],
      f"crate material slots {[m.name for m in crate[0].data.materials]}")
check([p.material_index for p in crate[0].data.polygons] == [0, 0, 3, 4, 1, 2], "per-face materials")
# Y-up (x, y, z) -> Blender (x, -z, y): crate.1 at source (0, 0.5, -2) lands at (0, 2, 0.5).
check(close(crate[1].matrix_world.translation, (0, 2, 0.5)), f"crate.1 at {tuple(crate[1].matrix_world.translation)}")
check(close(crate[0].matrix_world.translation, (-2, 0, 0.5)), "crate.0 position")
check(crate[0]["kind"] == "crate" and crate[0]["id"] == 0, "custom properties")
check(len(crate[0].data.uv_layers) == 2 and crate[0].data.color_attributes.get("Color"), "uv and colour layers")
# sRGB 0.5 is linear 0.2140.
check(abs(crate[0].data.color_attributes["Color"].data[0].color[0] - 0.2140) < 1e-3, "sRGB colours made linear")
check(crate[0].data["spindle_color_scale"] == 2.0 and crate[0].data["source_offset"] == 4096, "mesh properties")
raw = list(crate[1]["spindle_instance_colors"][:4])
check(raw == [64, 128, 255, 255], f"crate.1 instance colours stored as RGBA8 {raw}")
check(abs(crate[2].data.color_attributes["Color"].data[0].color[0] - 1.0) < 1e-6, "crate.2 copy has its colours")
mats = {m.name: m for m in bpy.data.materials}
slots = [dict(t) for t in mats["checker"]["spindle_textures"]]
check([t["role"] for t in slots] == ["base_color", "emission", "occlusion"], f"checker slots {slots}")
check(dict(slots[1]["source"]) == {"wrap_s": 1, "wrap_t": 2}, "raw sampler values kept")
check(mats["glow"]["spindle_depth_write"] is False or mats["glow"]["spindle_depth_write"] == 0, "depth_write kept")
check(mats["glow"]["spindle_blend"]["mode"] == "ADD" and mats["glow"]["spindle_blend"]["raw"]["equation"] == 32774,
      "blend kept with raw values")
check(mats["red"]["shader_id"] == 7, "material properties")
rig = objects["rig"]
check(rig.type == "ARMATURE" and [b.name for b in rig.data.bones] == ["root", "mid", "tip"], "bones")
check(rig.data.bones["tip"].parent.name == "mid", "bone hierarchy")
check(close(rig.data.bones["mid"].head_local, (0, 0, 1)), f"mid head {tuple(rig.data.bones['mid'].head_local)}")
column = objects["column"]
check(column.parent is rig and column.modifiers["Armature"].object is rig, "column is skinned to the rig")
check({g.name for g in column.vertex_groups} == {"root", "mid", "tip"}, "vertex groups")
total = sum(g.weight for g in column.data.vertices[0].groups)
check(abs(total - 0.8) < 1e-4, f"raw skin weights kept (sum {total:.4f})")
check(column.data["spindle_skin_weights"] == "raw", "raw weights flagged on the mesh")
cam = objects["cam"]
check(cam.type == "CAMERA" and abs(cam.data.angle_y - 0.8) < 1e-5 and cam.data.sensor_fit == "VERTICAL", "camera lens")
check(close(cam.matrix_world.translation, (0, -6, 1.5)), f"camera position {tuple(cam.matrix_world.translation)}")
view = cam.matrix_world.to_3x3() @ Vector((0, 0, -1))
check(close(view, (0, 1, 0)), f"camera looks along source -Z, Blender +Y ({tuple(view)})")
check({t.name for t in cam.animation_data.nla_tracks} == {"cam_move"}, "camera animation on an NLA track")
check(cam["source_offset"] == 8192, "camera provenance property")
tracks = {t.name for t in rig.animation_data.nla_tracks}
check(tracks == {"sway", "lift"}, f"NLA tracks {tracks}")
check(rig.animation_data.action is None, "no active action left on the rig")

# Export for Godot.
glb_path = os.path.join(out, "synthetic.glb")
passed = export.export_gltf(glb_path, collection)
skipped = sorted(set(export.GODOT_DEFAULTS) - set(passed))
print("exporter options skipped by this Blender:", skipped or "none")
doc = glb.read(glb_path)
check(doc["asset"]["version"] == "2.0", "glTF version")
nodes = {n.get("name"): n for n in doc["nodes"]}
for name in ("crate.0", "crate.1", "crate.2", "column", "rig", "root", "mid", "tip"):
    check(name in nodes, f"node {name} exported")
check("cam" not in nodes and not doc.get("cameras"), "no cameras by default")
check(nodes["crate.0"]["mesh"] == nodes["crate.1"]["mesh"], "crate.0 and crate.1 share one glTF mesh (instancing)")
check(nodes["crate.2"]["mesh"] != nodes["crate.0"]["mesh"], "crate.2's copy is its own glTF mesh")
check(len(doc["meshes"]) == 3, f"three meshes, found {len(doc['meshes'])}")
check(len(doc.get("skins", [])) == 1 and len(doc["skins"][0]["joints"]) == 3, "one skin with three joints")
skin_problems = glb.skin_problems(doc, "column", ["root", "mid", "tip"])
check(not skin_problems, f"column node bound to the rig's skin, with JOINTS_0 and WEIGHTS_0: {skin_problems}")
check(not [n for n in ("crate.0", "crate.1", "crate.2") if "skin" in nodes[n]], "unskinned crates have no skin")
check(sorted(a["name"] for a in doc.get("animations", [])) == ["lift", "sway"],
      f"two animations {sorted(a['name'] for a in doc.get('animations', []))}")
materials = {m["name"]: m for m in doc["materials"]}
check(set(materials) == {"checker", "red", "cutout", "cutout_gt", "glow"}, f"materials {set(materials)}")
_, binary = glb.load(glb_path)
WRAP = {"REPEAT": 10497, "CLAMP": 33071, "MIRROR": 33648}


def sampler(info):
    return doc["samplers"][doc["textures"][info["index"]].get("sampler", 0)] if "sampler" in doc["textures"][info["index"]] else {}


emissive = materials["checker"].get("emissiveTexture")
check(emissive is not None and emissive.get("texCoord") == 1, f"emission slot on UV 1 ({emissive})")
s = sampler(emissive)
check(s.get("wrapS", 10497) == WRAP["REPEAT"] and s.get("wrapT") == WRAP["MIRROR"], f"per-axis wrap {s}")
check(s.get("magFilter") == 9728, f"nearest filter {s}")
check(len(materials["checker"]["extras"]["spindle_textures"]) == 3, "all slots in material extras")
# Blender's preview keeps what the export keeps: GEQUAL 0.4 keeps byte 102 (0.4 itself) and drops 101, GREATER 0.4
# drops 102 and keeps 103.
for name, first in (("cutout", 102), ("cutout_gt", 103)):
    mat = bpy.data.materials[name]
    check(preview_alpha(mat, first / 255) == 1.0 and preview_alpha(mat, (first - 1) / 255) == 0.0,
          f"{name} preview keeps bytes {first} to 255")
check(preview_alpha(bpy.data.materials["cutout"], 0.4) == 1.0, "GEQUAL keeps alpha at the cutoff")
check(preview_alpha(bpy.data.materials["cutout_gt"], 0.4) == 0.0, "GREATER drops alpha at the cutoff")
gt = materials["cutout_gt"]
check(gt.get("alphaMode") == "MASK" and abs(gt.get("alphaCutoff") - schema.mask_cutoff("GREATER", 0.4)) < 1e-6,
      f"GREATER exported as half a step below the first byte above the cutoff ({gt.get('alphaCutoff')})")
check(gt["extras"]["spindle_alpha"]["compare"] == "GREATER", "requested compare kept in extras")
s = sampler(gt["pbrMetallicRoughness"]["baseColorTexture"])
check(s.get("wrapS") == WRAP["CLAMP"] and s.get("wrapT") == WRAP["CLAMP"], f"clamp wrap {s}")
glow = materials["glow"]
check(glow.get("alphaMode") == "BLEND", "glow blends")
check(glow["extras"]["spindle_depth_write"] in (False, 0) and glow["extras"]["spindle_blend"]["src"] == "ONE",
      f"depth and blend in extras {glow.get('extras')}")
check(materials["red"]["extras"]["shader_id"] == 7, "material properties in extras")
crate_mesh = doc["meshes"][nodes["crate.0"]["mesh"]]
check(crate_mesh["extras"]["spindle_color_scale"] == 2.0 and crate_mesh["extras"]["source_offset"] == 4096,
      f"mesh extras {crate_mesh.get('extras')}")
colour = glb.accessor(doc, binary, crate_mesh["primitives"][0]["attributes"]["COLOR_0"])[0]
check(abs(colour[0] - 0.2140) < 2e-3, f"COLOR_0 is linear ({colour})")
column_mesh = doc["meshes"][nodes["column"]["mesh"]]
weights = glb.accessor(doc, binary, column_mesh["primitives"][0]["attributes"]["WEIGHTS_0"])
check(all(abs(sum(w) - 1) < 1e-2 for w in weights), "exported weights are normalised")
check(column_mesh["extras"]["spindle_skin_weights"] == "raw", "raw-weight flag in mesh extras")
ref = nodes["crate.1"]["extras"]["spindle_instance_colors"]
sidecar = export.sidecar_path(glb_path)
check(ref["file"] == os.path.basename(sidecar) and ref["offset"] == 0 and ref["length"] == 96, f"sidecar ref {ref}")
with open(sidecar, "rb") as stream:
    check(stream.read()[:4] == bytes((64, 128, 255, 255)), "sidecar holds the RGBA8 run")
check(list(crate[1]["spindle_instance_colors"][:4]) == [64, 128, 255, 255], "raw colours restored after export")

# A failed export leaves the live scene as it was: the sidecar can't be written into a missing folder, so the export
# stops before any object is touched; a retry under another name then writes its own sidecar and refers to it.
layers = bpy.context.view_layer
layers.active_layer_collection = layers.layer_collection
raw_before = crate[1]["spindle_instance_colors"].to_list()
render = bpy.context.scene.render
fps_base_before = render.fps_base
check(len(raw_before) == 96, f"crate.1 holds a 96-byte colour array ({len(raw_before)})")
missing = os.path.join(out, "missing-folder", "bad.glb")
try:
    export.export_gltf(missing, collection)
    failed = False
except OSError:
    failed = True
check(failed, "an export into a missing folder fails")
check(not hasattr(crate[1]["spindle_instance_colors"], "keys")
      and crate[1]["spindle_instance_colors"].to_list() == raw_before, "colours untouched after the failed export")
check(layers.active_layer_collection == layers.layer_collection, "the active collection is unchanged")
check(render.fps_base == fps_base_before, "the scene's fps_base is unchanged")
check(not os.path.exists(os.path.dirname(missing)), "nothing was created for the failed export")
try:  # the exporter itself fails this time: its folder would have to be made inside a file
    export.export_gltf(os.path.join(glb_path, "bad.glb"), collection, instance_colors="inline")
    failed = False
except Exception:  # noqa: BLE001 - whatever the exporter raises, the scene must come back
    failed = True
check(failed, "an export below a file fails")
check(crate[1]["spindle_instance_colors"].to_list() == raw_before, "colours restored after a failed inline export")
check(render.fps_base == fps_base_before, "fps_base restored after a failed inline export")
retry = os.path.join(out, "retry.glb")
export.export_gltf(retry, collection)
retry_ref = {n.get("name"): n for n in glb.read(retry)["nodes"]}["crate.1"]["extras"]["spindle_instance_colors"]
check(retry_ref["file"] == "retry.instance-colors.bin", f"the retry refers to its own sidecar {retry_ref}")
with open(export.sidecar_path(retry), "rb") as stream:
    check(stream.read()[:96] == bytes(raw_before), "the retry wrote its own sidecar")
check(crate[1]["spindle_instance_colors"].to_list() == raw_before, "colours restored after the retry")
check(layers.active_layer_collection == layers.layer_collection, "the active collection is put back after export")
check(render.fps_base == fps_base_before, "fps_base put back after export")
check(not [n for n in os.listdir(out) if ".spindle-new-" in n], "no temporary sidecar left behind")
check("baseColorTexture" in materials["checker"]["pbrMetallicRoughness"], "checker has its texture")
check(close(materials["red"]["pbrMetallicRoughness"]["baseColorFactor"], (0.8, 0.1, 0.1, 1)), "red colour")
check(materials["cutout"].get("alphaMode") == "MASK", f"cutout alphaMode {materials['cutout'].get('alphaMode')}")
# GEQUAL 0.4 is exported half a step below byte 102 (0.4 itself), so a double reader keeps byte 102 too.
cutout_limit = materials["cutout"].get("alphaCutoff", 0.5)
check(abs(cutout_limit - schema.mask_cutoff("GEQUAL", 0.4)) < 1e-6 and 102 / 255 >= cutout_limit > 101 / 255,
      f"cutout alphaCutoff {cutout_limit}")
check(materials["cutout"].get("doubleSided") is True, "cutout is double-sided")
check(nodes["crate.0"].get("extras", {}).get("kind") == "crate", "extras carry custom properties")
# glTF is Y-up again: crate.1 back at the source position (0, 0.5, -2).
check(close(nodes["crate.1"]["translation"], (0, 0.5, -2)), f"crate.1 glTF translation {nodes['crate.1']['translation']}")
attributes = doc["meshes"][nodes["crate.0"]["mesh"]]["primitives"][0]["attributes"]
check({"POSITION", "NORMAL", "TEXCOORD_0"} <= set(attributes), f"crate attributes {sorted(attributes)}")
check(len(doc.get("images", [])) == 2, "two embedded images")

# Cinematic export: cameras on, colours inline.
cam_path = os.path.join(out, "synthetic-cinematic.glb")
export.export_gltf(cam_path, collection, instance_colors="inline", export_cameras=True)
doc2, binary2 = glb.load(cam_path)
nodes2 = {n.get("name"): n for n in doc2["nodes"]}
check(len(doc2.get("cameras", [])) == 1 and abs(doc2["cameras"][0]["perspective"]["yfov"] - 0.8) < 1e-5,
      "camera exported with its field of view")
check("cam_move" in {a["name"] for a in doc2["animations"]}, "camera animation exported")
cam_index = list(n.get("name") for n in doc2["nodes"]).index("cam")
moves = [c for a in doc2["animations"] if a["name"] == "cam_move" for c in a["channels"]
         if c["target"]["node"] == cam_index and c["target"]["path"] == "translation"]
check(moves, "camera translation channel")
sampler2 = next(a for a in doc2["animations"] if a["name"] == "cam_move")["samplers"][moves[0]["sampler"]]
last = glb.accessor(doc2, binary2, sampler2["output"])[-1]
check(close(last, (2, 1.5, 5), 1e-3), f"camera ends at the source position (2, 1.5, 5): {last}")
inline = nodes2["crate.1"]["extras"]["spindle_instance_colors"]
check(inline["format"] == "RGBA8" and inline["data"].startswith("QID/"), f"inline base64 colours {inline}")

# Provenance survives a .blend save and reload.
blend_path = os.path.join(out, "synthetic.blend")
bpy.ops.wm.save_as_mainfile(filepath=blend_path)
bpy.ops.wm.open_mainfile(filepath=blend_path)
check(bpy.data.objects["crate.0"]["kind"] == "crate" and bpy.data.objects["cam"]["source_offset"] == 8192,
      "object provenance after reload")
check(bpy.data.meshes["crate"]["source_offset"] == 4096 and bpy.data.materials["red"]["shader_id"] == 7,
      "mesh and material provenance after reload")

# Re-import into an empty file.
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb_path)
names = {o.name for o in bpy.data.objects}
check({"crate.0", "crate.1", "crate.2", "column", "rig"} <= names, f"re-imported objects {sorted(names)}")
check(bpy.data.objects["crate.0"].data.get("spindle_color_scale") == 2.0, "mesh extras re-imported")
again = bpy.data.objects
check(again["crate.0"].data is again["crate.1"].data, "re-imported crates still share a mesh")
check(len(bpy.data.actions) >= 2, f"re-imported actions {len(bpy.data.actions)}")
check(close(again["crate.1"].matrix_world.translation, (0, 2, 0.5), 1e-3), "re-imported crate.1 position")

# Source-exact meshes keep a repeated triangle; the default build lets validate merge it, and exact records that.
bpy.ops.wm.read_factory_settings(use_empty=True)
tri = {"positions": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1, 2], [0, 1, 2]]}
twins = {"schema": "spindle/scene", "version": 1, "units": {"up": "Y", "scale": 1.0},
         "meshes": [dict(tri, name="merged"), dict(tri, name="kept", exact=True)],
         "objects": [{"name": "merged", "mesh": 0}, {"name": "kept", "mesh": 1}]}
twin_collection = build.build(twins, out)
twin_objects = {o.name: o for o in twin_collection.all_objects}
check(len(twin_objects["merged"].data.polygons) == 1, "default build: validate merges the repeated triangle")
kept = twin_objects["kept"].data
check(len(kept.polygons) == 2 and len(kept.vertices) == 6, f"exact mesh keeps both triangles ({len(kept.polygons)})")
record = kept["spindle_exact_split"].to_dict()
check(list(record["repeated_faces"]) == [1] and list(record["source_vertices"]) == [0, 1, 2]
      and record["first_added"] == 3, f"exact mesh records the split {record}")
twin_glb = os.path.join(out, "twins.glb")
export.export_gltf(twin_glb, twin_collection)
twin_doc = glb.read(twin_glb)
counts = {m["name"]: twin_doc["accessors"][m["primitives"][0]["indices"]]["count"] for m in twin_doc["meshes"]}
check(counts == {"merged": 3, "kept": 6}, f"exported index counts {counts}")
kept_doc = next(m for m in twin_doc["meshes"] if m["name"] == "kept")
_, twin_binary = glb.load(twin_glb)
points = glb.accessor(twin_doc, twin_binary, kept_doc["primitives"][0]["attributes"]["POSITION"])
check(len(points) == 6 and len({tuple(round(c, 6) for c in p) for p in points}) == 3,
      f"the glTF keeps the copies, at the source positions ({points})")
check(kept_doc.get("extras", {}).get("spindle_exact_split", {}).get("repeated_faces") == [1],
      f"split record in mesh extras {kept_doc.get('extras')}")
check(len(twin_objects["kept"].data.polygons) == 2, "the export left the exact mesh's faces in place")
from spindle.core import schema  # noqa: E402
try:
    schema.validate(dict(twins, meshes=[dict(tri, name="bad", exact="yes")], objects=[]))
    refused = False
except schema.SchemaError:
    refused = True
check(refused, "a non-boolean exact is refused")

# A skinned mesh without its armature is refused before anything is built: it would export with no skin.
bpy.ops.wm.read_factory_settings(use_empty=True)
unbound = fixture.scene()
del unbound["objects"][4]["armature"]
before = len(bpy.data.collections)
try:
    build.build(unbound, out)
    refusal = None
except schema.SchemaError as error:
    refusal = str(error)
check(refusal is not None and "objects[4].armature" in refusal and '"column"' in refusal,
      f"a skinned mesh without an armature is refused, naming the object ({refusal})")
check(len(bpy.data.collections) == before, "nothing built for the refused scene")

# The add-on shell registers and unregisters cleanly, with its menu operators and preferences.
import spindle  # noqa: E402
from spindle.core import ui  # noqa: E402
spindle.register()
check(all(cls.is_registered for cls in ui.CLASSES), "operators and preferences registered")
spindle.unregister()
check(not any(cls.is_registered for cls in ui.CLASSES), "operators and preferences unregistered")
print(f"blender round trip: PASS ({checks} checks), {glb_path} {os.path.getsize(glb_path)} bytes")
