"""Headless Blender test of spindle/core/combine.py: exports of three kinds combined into one packed .blend.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_combine.py -- OUT_FOLDER

Makes its own synthetic sources (a textured glTF Separate export, a GLB, an OBJ), combines them, reopens the result
and runs the read-back checks, then checks each refusal leaves nothing behind.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import bpy  # noqa: E402

from spindle.core import combine, readback  # noqa: E402

checks = 0


def check(condition, text):
    global checks
    if not condition:
        raise AssertionError(text)
    checks += 1


out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "local", "combine")
os.makedirs(out, exist_ok=True)


def sources():
    """A textured quad exported as glTF Separate and as GLB, and a triangle as OBJ."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add(size=2)
    plane = bpy.context.object
    plane.name = "slab"
    image = bpy.data.images.new("checker", 8, 8)
    image.generated_type = "COLOR_GRID"
    image.filepath_raw = os.path.join(out, "checker.png")
    image.file_format = "PNG"
    image.save()
    material = bpy.data.materials.new("slab")
    material.use_nodes = True
    tex = material.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    material.node_tree.links.new(tex.outputs["Color"], material.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
    plane.data.materials.append(material)
    gltf = os.path.join(out, "slab.gltf")
    glb = os.path.join(out, "copy.glb")
    bpy.ops.export_scene.gltf(filepath=gltf, export_format="GLTF_SEPARATE")
    plane.location.x = 3
    bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB")
    obj = os.path.join(out, "floor.obj")
    with open(obj, "w") as stream:
        stream.write("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    return [gltf, glb, obj]


paths = sources()
blend = os.path.join(out, "combined.blend")
for leftover in (blend, os.path.join(out, "bad.blend")):
    if os.path.exists(leftover):
        os.remove(leftover)
report = combine.combine(paths, blend)
check([r[0] for r in report] == ["slab.gltf", "copy.glb", "floor.obj"], f"report order: {report}")
check([r[2] for r in report] == [2, 2, 1], f"faces (glTF triangulates the quad): {report}")
check(combine.main([blend, paths[2]]) == 1, "an existing output is refused")

bpy.ops.wm.open_mainfile(filepath=blend, load_ui=False)
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
check(len(meshes) == 3, f"three meshes: {[o.name for o in meshes]}")
check(all(bpy.data.collections.get(n) for n in ("slab", "copy", "floor")), "one collection per source")
check(sorted(round(o.matrix_world.translation.x) for o in meshes) == [0, 0, 3], "placements kept")
check(any(i.packed_file and i.size[0] == 8 for i in bpy.data.images), "the texture is packed")
problems = readback.verify(bpy.context.scene, packed=True)
check(problems == [], f"read-back: {problems}")

bad = os.path.join(out, "bad.blend")
# Inputs broken on purpose go in refusals/, which the glTF validator skips.
refusals = os.path.join(out, "refusals")
os.makedirs(refusals, exist_ok=True)
two = os.path.join(refusals, "two.gltf")
with open(two, "w") as stream:
    json.dump({"asset": {"version": "2.0"}, "scenes": [{}, {}]}, stream)
nolib = os.path.join(refusals, "nolib.obj")
with open(nolib, "w") as stream:
    stream.write("mtllib absent.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
points = os.path.join(refusals, "points.obj")
with open(points, "w") as stream:
    stream.write("v 0 0 0\n")
broken = os.path.join(refusals, "broken.glb")
with open(broken, "wb") as stream:
    stream.write(b"glTF" + bytes(8))
for source, words in ((two, "more than one scene"), (nolib, "material library"), (points, "no polygon meshes"),
                      (broken, "invalid GLB"), (os.path.join(refusals, "notes.txt"), "expected an existing")):
    try:
        combine.combine([source], bad)
        check(False, f"{source} was accepted")
    except ValueError as error:
        check(words in str(error), f"{source}: {error}")
    check(not os.path.exists(bad), f"{source} left an output behind")
try:
    combine.combine([paths[2]], os.path.join(out, "scene.txt"))
    check(False, "a non-.blend output was accepted")
except ValueError:
    checks += 1
print(f"combine: {checks} checks passed")
