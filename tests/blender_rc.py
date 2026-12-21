"""Headless Blender test of the R&C readers: synthetic inputs -> reader -> core build -> Godot glTF export.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_rc.py -- OUT_FOLDER

Uses only the synthetic fixtures of tests/test_rc_*.py. Fails (exit 1) on the first wrong count or value. Prints
"note:" lines for core behaviour that differs from the readers' fidelity choices (for the core's owners to decide).
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bpy  # noqa: E402

import glb  # noqa: E402
import rc_fixtures as fx  # noqa: E402
import test_rc_actors  # noqa: E402
import test_rc_hd_actors  # noqa: E402
import test_rc_hd_level  # noqa: E402
import test_rc_later_level  # noqa: E402
import test_rc_tods  # noqa: E402
from spindle.core import build, export, schema  # noqa: E402
from spindle.formats import rc  # noqa: E402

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


out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "local", "blender_rc")
os.makedirs(out, exist_ok=True)


def run(name, scene):
    schema.validate(scene)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    collection = build.build(scene, out)
    path = os.path.join(out, name + ".glb")
    export.export_gltf(path, collection)
    doc = glb.read(path)
    check(doc["asset"]["version"] == "2.0", f"{name}: glTF written")
    return {o.name: o for o in collection.all_objects}, doc


def source(name):
    folder = os.path.join(out, "src", name)
    os.makedirs(folder, exist_ok=True)
    return folder


# HD level (rc1): instanced Ties, DDS textures, CLIP materials, a repeated triangle.
level = test_rc_hd_level.write_level(source("hd"), test_rc_hd_level.engine_blob(), test_rc_hd_level.vram_blob())
scene = rc.read_level(level, {"game": "rc1", "texture_dir": os.path.join(out, "tex-hd")})
objects, doc = run("rc1_level", scene)
a, b = objects["Tie_0018_00000"], objects["Tie_0018_00001"]
check(a.data is b.data, "Tie instances share one mesh")
faces = len(a.data.polygons)
check(faces == 3, f"Tie keeps its repeated triangle (3 faces, got {faces})")
split = a.data.get("spindle_exact_split")
check(split is not None and list(split["repeated_faces"]), "Tie mesh records the exact split")
check(close(b.matrix_world.translation, (1000, -1000, 0.5)), f"Tie B at {tuple(b.matrix_world.translation)}")
images = [i for i in bpy.data.images if i.filepath.endswith(".dds")]
check(images and all(tuple(i.size) == (4, 4) for i in images), "DDS textures load at 4x4")
materials = {m["name"]: m for m in doc["materials"]}
check(materials["Texture_0000_Tie_5a"].get("alphaMode") == "MASK", "Tie material exports as MASK")
# The game's GEQUAL test: glTF and Godot keep alpha >= alphaCutoff, exported half a step below the reference byte,
# so the reference passes and the byte below fails whether a reader compares in float32 or in double.
for name, ref in (("Texture_0000_Tie_5a", 255), ("Texture_0001_Shrub_0f", 190)):
    limit = materials[name].get("alphaCutoff", 0.5)
    check(abs(limit - (ref - 0.5) / 255) < 1e-6, f"glTF {name} alphaCutoff {limit}, want ({ref} - 0.5)/255")
    check(ref / 255 >= limit > (ref - 1) / 255, f"glTF {name} keeps byte {ref} and drops {ref - 1}")
    check(materials[name].get("extras", {}).get("spindle_alpha", {}).get("compare") == "GEQUAL", f"{name} GEQUAL")
# Blender's preview keeps the same texels as the game's GEQUAL test: alpha at the reference is kept (every Tie texel,
# at cutoff 1.0), one 8-bit step below is not.
for name, ref in (("Texture_0000_Tie_5a", 255), ("Texture_0001_Shrub_0f", 190)):
    mat = bpy.data.materials[name]
    limit = next(n for n in mat.node_tree.nodes if n.type == "MATH" and n.operation == "LESS_THAN").inputs[1]
    check(abs(limit.default_value - (ref - 0.5) / 255) < 1e-6, f"{name} preview cutoff ({ref} - 0.5)/255")
    check(preview_alpha(mat, ref / 255) == 1.0, f"{name}: preview keeps alpha {ref}/255")
    check(preview_alpha(mat, (ref - 1) / 255) == 0.0, f"{name}: preview drops alpha {ref - 1}/255")
check(objects["Terrain_0000"].data.color_attributes.get("Color") is not None, "terrain colours")
# Linear colours stay as given (8/255 is not decoded from sRGB); the game's x2 is the mesh's colour scale.
colour = objects["Terrain_0000"].data.color_attributes["Color"].data[0].color
check(abs(colour[0] - 8 / 255) < 1e-6, f"terrain colour kept linear ({colour[0]:.6f})")
terrain_mesh = next(m for m in doc["meshes"] if m["name"] == "Terrain_0000")
check(terrain_mesh.get("extras", {}).get("spindle_color_scale") == 2.0, "terrain colour scale in the mesh extras")
# Wrap per axis reaches the glTF samplers: the Tie batch flags say MIRROR, the Shrub's CLAMP (to edge).
def sampler(material_name):
    texture = doc["textures"][materials[material_name]["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
    found = doc.get("samplers", [])[texture["sampler"]] if "sampler" in texture else {}
    return found.get("wrapS", 10497), found.get("wrapT", 10497)


check(sampler("Texture_0000_Tie_5a") == (33648, 33648), f"Tie sampler MIRROR ({sampler('Texture_0000_Tie_5a')})")
check(sampler("Texture_0001_Shrub_0f") == (33071, 33071), f"Shrub sampler CLAMP ({sampler('Texture_0001_Shrub_0f')})")
slots = materials["Texture_0000_Tie_5a"].get("extras", {}).get("spindle_textures", [])
check(slots and slots[0].get("source") == {"wrap_s": 2, "wrap_t": 2}, f"Tie slot raw wrap codes in extras ({slots})")
# Depth write (from the texture entry) reaches the material extras.
check(materials["Texture_0000_Tie_5a"].get("extras", {}).get("spindle_depth_write") is True, "Tie depth write on")
check(materials["Texture_0001_Shrub_0f"].get("extras", {}).get("spindle_depth_write") is False, "Shrub depth write off")
# Mesh and material properties reach Blender's custom properties and the glTF extras.
check(a.data.get("degenerate", "").startswith("0 0 1 "), "Tie mesh keeps its degenerate triangle record")
check(materials["Texture_0000_Tie_5a"].get("extras", {}).get("draw_kind") == "Tie", "material properties as extras")
tie_mesh = next(m for m in doc["meshes"] if m["name"] == "Tie_0018")
check(tie_mesh.get("extras", {}).get("source", "").startswith("blob=engine"), "mesh properties as extras")

# Default texture folders: two clean conversions of the same level, each from its own temporary root (so each
# decodes into its own new temporary texture folder), give byte-identical GLBs, and no path reaches the glTF.
def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


for label, convert in (
        ("rc1_level", lambda src: rc.read_level(test_rc_hd_level.write_level(
            src, test_rc_hd_level.engine_blob(), test_rc_hd_level.vram_blob()), {"game": "rc1"})),
        ("qfb_level", lambda src: rc.read_level(fx.psarc(
            os.path.join(src, "prologue", "level_cached.psarc"),
            [("lv/main.dat", test_rc_later_level.qfb_main()), ("lv/vertices.dat", test_rc_later_level.qfb_vertices()),
             ("lv/textures.dat", test_rc_later_level.textures_dat())]), {"game": "qfb"}))):
    blobs, roots = [], []
    for n in "ab":
        root = os.path.join(out, "default-textures", f"{label}_{n}")
        roots.append(root)
        os.makedirs(os.path.join(root, "tmp"))
        os.makedirs(os.path.join(root, "src", "prologue"))
        tempfile.tempdir = os.path.join(root, "tmp")
        try:
            scene = convert(os.path.join(root, "src"))
        finally:
            tempfile.tempdir = None
        check(all(t["path"].startswith(os.path.join(root, "tmp", "ps3bt-rc-textures-")) for t in scene["textures"]),
              f"{label} {n}: textures in a new temporary folder")
        run(f"{label}_default_{n}", scene)
        with open(os.path.join(out, f"{label}_default_{n}.glb"), "rb") as stream:
            blobs.append(stream.read())
    doc = glb.read(os.path.join(out, f"{label}_default_a.glb"))
    found = [s for s in strings(doc) if os.path.isabs(s) or "ps3bt-rc-textures" in s or any(r in s for r in roots)]
    check(not found, f"{label}: no local path in the glTF ({found})")
    check(blobs[0] == blobs[1], f"{label}: two default-folder conversions give byte-identical GLBs")

# Later level (qfb): yards, Y-up, PNG textures.
folder = os.path.join(source("qfb"), "prologue")
os.makedirs(folder, exist_ok=True)
path = fx.psarc(os.path.join(folder, "level_cached.psarc"),
                [("lv/main.dat", test_rc_later_level.qfb_main()), ("lv/vertices.dat", test_rc_later_level.qfb_vertices()),
                 ("lv/textures.dat", test_rc_later_level.textures_dat())])
objects, doc = run("qfb_level", rc.read_level(path, {"game": "qfb", "texture_dir": os.path.join(out, "tex-qfb")}))
tie = objects["Tie_0_00000"]
# Source Y-up (10, 0, -5) yards -> Blender Z-up (10, 5, 0) x 0.9144 m.
check(close(tie.matrix_world.translation, (9.144, 4.572, 0), 1e-3), f"qfb Tie at {tuple(tie.matrix_world.translation)}")
check(any(i.filepath.endswith(".png") and tuple(i.size) == (2, 2) for i in bpy.data.images), "PNG texture loads")
nodes = {n.get("name"): n for n in doc["nodes"]}
check(close(nodes["Tie_0_00000"]["translation"], (9.144, 0, -4.572), 1e-3), "glTF back in Y-up metres")

# Later actor (a4o): armature, skin groups, reordered bones.
folder = source("a4o")
path = test_rc_actors.cache(os.path.join(folder, "level_cached.psarc"))
objects, doc = run("a4o_actor", rc.read_actor(path, {"game": "a4o", "texture_dir": os.path.join(out, "tex-a4o")}))
rig = objects["Actor_123456789abcdef"]
check(rig.type == "ARMATURE" and len(rig.data.bones) == 3, "actor armature with three bones")
check(rig.data.bones["Joint_001"].parent.name == "Joint_002", "bone parent listed after its child")
skin = objects["Actor_123456789abcdef_Skin"]
check({g.name for g in skin.vertex_groups} == {"Joint_000", "Joint_001", "Joint_002"}, "actor vertex groups")
check(len(doc.get("skins", [])) == 1, "actor exports one skin")
actor_mesh = next(m for m in doc["meshes"] if m["name"] == "Actor_123456789abcdef_Skin")
check(actor_mesh.get("extras", {}).get("spindle_skin_weights") == "raw", "actor mesh flagged raw weights")

# HD actor (rc1): resident skinned and rigid models.
engine = test_rc_hd_actors.with_resident(test_rc_hd_level.engine_blob(),
                                         [(5, test_rc_hd_actors.skinned()), (6, test_rc_hd_actors.rigid())])
level = test_rc_hd_level.write_level(source("hd-actor"), engine, test_rc_hd_level.vram_blob())
objects, doc = run("rc1_actor", rc.read_hd_actor(level, {"game": "rc1", "texture_dir": os.path.join(out, "tex-hda")}))
check(objects["Actor_5"].type == "ARMATURE" and len(objects["Actor_5"].data.bones) == 3, "HD actor armature")
check(objects["Actor_6_skin"].type == "MESH" and objects["Actor_6_skin"]["rigid_actor"], "rigid HD actor")
moby = {m["name"]: m for m in doc["materials"]}["Texture_0000_Moby_05"].get("extras", {}).get("spindle_blend", {})
check(moby.get("mode") == "ALPHA" and moby.get("dst") == "ONE_MINUS_SRC_ALPHA", f"Moby blend in the extras ({moby})")
# Vertex 1's only weight is 100/255 in the scene (raw, skin normalize false): Blender keeps it, glTF normalises it.
groups = objects["Actor_5_skin"].data.vertices[1].groups
check(len(groups) == 1, f"HD actor vertex 1 has one group ({len(groups)})")
check(abs(groups[0].weight - 100 / 255) < 1e-4, f"HD actor raw weight kept in Blender ({groups[0].weight:.4f})")
hd_mesh = next(m for m in doc["meshes"] if m["name"] == "Actor_5_skin")
check(hd_mesh.get("extras", {}).get("spindle_skin_weights") == "raw", "HD actor mesh flagged raw weights")
# Tools of Destruction (ported from Insomniac_Blender): inline Moby clips, vegetation and gameplay Mobys, collision.
folder = source("tods")
path = os.path.join(folder, "level_cached.psarc")
fx.psarc(path, [("l/main.dat", test_rc_tods.tods_main()), ("l/vertices.dat", test_rc_tods.tods_vertices()),
                ("l/textures.dat", test_rc_later_level.textures_dat())])
objects, doc = run("tods_actor", rc.read_actor(path, {"game": "tods", "actors": "all",
                                                      "texture_dir": os.path.join(out, "tex-tods")}))
rig = next(o for o in objects.values() if o.type == "ARMATURE")
actions = sorted(t.name for t in rig.animation_data.nla_tracks)
check(actions == ["Actor_0_walk_cycle", "Actor_0_wrap"], f"tods clips become actions ({actions})")
names = sorted(a.get("name") for a in doc.get("animations", []))
check(names == ["Actor_0_walk_cycle", "Actor_0_wrap"], f"tods clips export as glTF animations ({names})")
check(bpy.data.actions["Actor_0_walk_cycle"]["spindle_fps"] == 15.0, "pair-frame clip at half the rate")
# Its two keys, one source frame apart at 15 fps, are 1/15 s apart in the GLB whatever Blender's scene rate.
_, binary = glb.load(os.path.join(out, "tods_actor.glb"))
walk = next(a for a in doc["animations"] if a["name"] == "Actor_0_walk_cycle")
times = [[t[0] for t in glb.accessor(doc, binary, s["input"])] for s in walk["samplers"]]
spans = sorted({(round(t[0], 6), round(t[-1], 6)) for t in times})
check(spans == [(0.0, round(1 / 15, 6))], f"tods walk cycle keys 0 and 1/15 s apart ({spans})")

fx.psarc(path, [("l/main.dat", test_rc_tods.tods_main(extra=test_rc_tods.level_sections())),
                ("l/vertices.dat", test_rc_tods.level_vertices()),
                ("l/textures.dat", test_rc_later_level.textures_dat())])
objects, doc = run("tods_level", rc.read_level(path, {"game": "tods", "texture_dir": os.path.join(out, "tex-tl")}))
for prefix in ("Shrub_0_", "Foliage_0_", "Tie_0_", "Terrain_0_"):
    check(any(n.startswith(prefix) for n in objects), f"tods level has {prefix}* objects")
check(len(objects["Terrain_0_00000"].data.uv_layers) == 2, "tods terrain keeps its lightmap UV layer")
check(any(i.name.startswith("Cube_0_") for i in bpy.data.images), "tods cube faces load")

collision = os.path.join(folder, "collision.dat")
with open(collision, "wb") as stream:
    stream.write(test_rc_tods.collision_dat())
objects, doc = run("tods_collision", rc.read_collision(collision, {"game": "tods"}))
tie = objects["Collision_Tie_000001"]
check(len(tie.data.polygons) == 2, f"collision prototype keeps its faces ({len(tie.data.polygons)})")
at = tuple(tie.matrix_world.translation)
check(close(at, (9.144, 0, 0)), f"collision Tie (10 yards) at {at} metres")
print(f"blender rc readers: PASS ({checks} checks)")
