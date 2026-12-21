"""Headless Blender test of texture images and alpha tests in materials.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_materials.py -- OUT_FOLDER

- One PNG used as an sRGB base colour and as a Non-Color normal map, in both slot orders: each image node keeps its
  own colour space, and a second import (or another scene using the same file) leaves the first materials alone.
- alpha_compare GEQUAL and GREATER: for every cutoff tried, the exported glTF, applied as MASK applies it
  (alpha >= alphaCutoff) with the byte as a double and as a float32, keeps exactly the bytes b with b / 255 >= cutoff
  (GEQUAL) or > cutoff (GREATER), and Blender's preview keeps the same bytes.

Prints every failed check, then fails (exit 1) if there was one. Writes OUT_FOLDER/alpha.glb.
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bpy  # noqa: E402

import fixture  # noqa: E402
import glb  # noqa: E402
from spindle.core import build, export  # noqa: E402

checks = 0
failures = []


def check(condition, text):
    global checks
    checks += 1
    if not condition:
        failures.append(text)
        print("FAIL:", text)


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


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

# --- GEQUAL and GREATER alpha cutoffs ------------------------------------------------------------------------------
CUTOFFS = {"GREATER": [0.5, 0.3337, 0.999, 0.0, 1 / 255, 127 / 255, 128 / 255, 254 / 255, 1.0],
           "GEQUAL": [0.5, 0.3337, 0.0, 1.0, 1 / 255, 51 / 255, 102 / 255, 127 / 255, 128 / 255, 190 / 255,
                      254 / 255]}
PREFIX = {"GREATER": "gt", "GEQUAL": "ge"}
materials = [{"name": f"{PREFIX[compare]}{k}", "base_color": [1, 1, 1, 1], "base_color_texture": 0,
              "alpha_mode": "CLIP", "alpha_cutoff": c, "alpha_compare": compare}
             for compare, cutoffs in CUTOFFS.items() for k, c in enumerate(cutoffs)]
alpha_scene = scene("alpha", [{"name": "alpha_tex", "path": "shared.png", "colorspace": "sRGB"}], materials)
collection = build.build(alpha_scene, out)
glb_path = os.path.join(out, "alpha.glb")
export.export_gltf(glb_path, collection)
exported = {m["name"]: m for m in glb.read(glb_path).get("materials", [])}


def preview_keeps(material, alpha):
    """Blender's preview of the material for a texel of this alpha, evaluated in float32 like the shader."""
    bsdf = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")

    def value(socket):
        if not socket.is_linked:
            return f32(socket.default_value)
        node = socket.links[0].from_node
        if node.type != "MATH":
            return f32(alpha)
        if node.operation in ("LESS_THAN", "GREATER_THAN"):
            a, b = value(node.inputs[0]), value(node.inputs[1])
            return float(a < b if node.operation == "LESS_THAN" else a > b)
        if node.operation == "SUBTRACT":
            return value(node.inputs[0]) - value(node.inputs[1])
        raise AssertionError(f"unexpected Math node {node.operation}")
    return value(bsdf.inputs["Alpha"]) >= 0.5


for spec in materials:
    cutoff, name, compare = spec["alpha_cutoff"], spec["name"], spec["alpha_compare"]
    want = [b for b in range(256) if (b / 255 > cutoff if compare == "GREATER" else b / 255 >= cutoff)]
    mat = exported.get(name, {})
    check(mat.get("alphaMode") == "MASK", f"{name} (cutoff {cutoff}): alphaMode {mat.get('alphaMode')}")
    limit = mat.get("alphaCutoff", 0.5)
    factor = mat.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1, 1, 1, 1])[3]
    # glTF MASK: the texel is kept when factor * texture alpha >= alphaCutoff. Test the byte as a double (b / 255)
    # and as the float32 a GPU samples.
    for label, alpha in (("double", lambda b: b / 255), ("float32", lambda b: f32(b / 255))):
        got = [b for b in range(256) if factor * alpha(b) >= limit]
        check(got == want, f"{name} (cutoff {cutoff}), {label}: exported alphaCutoff {limit}, factor {factor} keeps "
              f"{len(got)} bytes from {got[:1]}, want {len(want)} from {want[:1]}")
    seen = [b for b in range(256) if preview_keeps(bpy.data.materials[name], b / 255)]
    check(seen == want, f"{name} (cutoff {cutoff}): Blender preview keeps {len(seen)} bytes from {seen[:1]}, "
          f"want {len(want)} from {want[:1]}")
    extras = mat.get("extras", {}).get("spindle_alpha", {})
    check(extras.get("compare") == compare and abs(extras.get("cutoff", -1) - cutoff) < 1e-9,
          f"{name}: the requested test is kept in extras ({extras})")

if failures:
    raise AssertionError(f"blender materials: FAIL ({len(failures)} of {checks} checks)")
print(f"blender materials: PASS ({checks} checks), {glb_path} {os.path.getsize(glb_path)} bytes")
