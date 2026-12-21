"""Headless Blender test of texture images and alpha tests in materials.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_materials.py -- OUT_FOLDER

- One PNG used as an sRGB base colour and as a Non-Color normal map, in both slot orders: each image node keeps its
  own colour space, and a second import (or another scene using the same file) leaves the first materials alone.

Prints every failed check, then fails (exit 1) if there was one.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bpy  # noqa: E402

import fixture  # noqa: E402
from spindle.core import build  # noqa: E402

checks = 0
failures = []


def check(condition, text):
    global checks
    checks += 1
    if not condition:
        failures.append(text)
        print("FAIL:", text)


out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "local", "materials")
os.makedirs(out, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
fixture.png(os.path.join(out, "shared.png"))
QUAD = {"positions": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], "faces": [[0, 1, 2, 3]],
        "uvs": [[[0, 0], [1, 0], [1, 1], [0, 1]]]}


def scene(name, textures, materials):
    """A scene with the given textures and materials and one quad per material."""
    return {"schema": "spindle/scene", "version": 1, "name": name, "textures": textures, "materials": materials,
            "meshes": [dict(QUAD, name=f"{name}.{m['name']}", face_materials=[i]) for i, m in enumerate(materials)],
            "objects": [{"name": f"{name}.{m['name']}", "mesh": i} for i, m in enumerate(materials)]}


def image_nodes(material):
    """{role: (image, colour space)} for the material's base colour and normal image nodes."""
    tree = material.node_tree
    bsdf = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    result = {}
    base = bsdf.inputs["Base Color"].links
    if base and base[0].from_node.type == "TEX_IMAGE":
        result["base_color"] = base[0].from_node.image
    normal = bsdf.inputs["Normal"].links
    if normal and normal[0].from_node.type == "NORMAL_MAP":
        tex = normal[0].from_node.inputs["Color"].links[0].from_node
        result["normal"] = tex.image
    return result


def state(material):
    """What a later import must not change: each slot's image, its name, file and colour space."""
    return {role: (image.as_pointer(), image.name, image.filepath, image.colorspace_settings.name)
            for role, image in image_nodes(material).items()}


# --- One file in two colour spaces -----------------------------------------------------------------------------
SRGB = {"name": "albedo", "path": "shared.png", "colorspace": "sRGB"}
DATA = {"name": "bumps", "path": "shared.png", "colorspace": "Non-Color"}
ORDERS = {"srgb_first": ([SRGB, DATA], 0, 1), "data_first": ([DATA, SRGB], 1, 0)}
built = {}
for order, (textures, base, normal) in ORDERS.items():
    spec = scene(order, textures, [{"name": f"{order}.mat", "base_color_texture": base, "normal_texture": normal}])
    build.build(spec, out)
    mat = bpy.data.materials[f"{order}.mat"]
    images = image_nodes(mat)
    check(set(images) == {"base_color", "normal"}, f"{order}: both slots have image nodes ({sorted(images)})")
    if set(images) != {"base_color", "normal"}:
        continue
    check(images["base_color"].colorspace_settings.name == "sRGB",
          f"{order}: base colour image is sRGB ({images['base_color'].colorspace_settings.name})")
    check(images["normal"].colorspace_settings.name == "Non-Color",
          f"{order}: normal image is Non-Color ({images['normal'].colorspace_settings.name})")
    check(images["base_color"] != images["normal"], f"{order}: the two colour spaces get two images")
    built[order] = state(mat)

# The second scene used the same file in the same two colour spaces: the first scene's images are unchanged.
check(state(bpy.data.materials["srgb_first.mat"]) == built.get("srgb_first"),
      f"srgb_first unchanged by the data_first import: {built.get('srgb_first')} -> "
      f"{state(bpy.data.materials['srgb_first.mat'])}")
check(sum(1 for im in bpy.data.images if im.name.startswith(("albedo", "bumps"))) == 2,
      f"the same file in the same colour space is reused: {sorted(im.name for im in bpy.data.images)}")

# A scene that uses the file only as a Non-Color image under another name leaves both materials alone.
before = {name: state(bpy.data.materials[f"{name}.mat"]) for name in ORDERS}
build.build(scene("other", [dict(DATA, name="mask")], [{"name": "other.mat", "base_color_texture": 0}]), out)
after = {name: state(bpy.data.materials[f"{name}.mat"]) for name in ORDERS}
check(after == before, f"a later import leaves earlier materials unchanged: {before} -> {after}")
other = image_nodes(bpy.data.materials["other.mat"])["base_color"]
check(other.colorspace_settings.name == "Non-Color", f"the later import's own colour space ({other.colorspace_settings.name})")

# Re-importing the first scene changes nothing in the first copy either.
build.build(scene("srgb_first", ORDERS["srgb_first"][0], [{"name": "again.mat", "base_color_texture": 0,
                                                            "normal_texture": 1}]), out)
check(state(bpy.data.materials["srgb_first.mat"]) == built.get("srgb_first"), "a repeated import changes nothing")
again = image_nodes(bpy.data.materials["again.mat"])
check(again.get("base_color") is not None and again["base_color"].colorspace_settings.name == "sRGB"
      and again.get("normal") is not None and again["normal"].colorspace_settings.name == "Non-Color",
      "a repeated import gets the right colour space in each slot")

if failures:
    raise AssertionError(f"blender materials: FAIL ({len(failures)} of {checks} checks)")
print(f"blender materials: PASS ({checks} checks)")
