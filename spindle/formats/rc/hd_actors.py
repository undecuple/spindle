"""rc.hd_actor: Moby models of the four HD profiles, resident in a level's engine or in its Moby packs.

Adapted from rc-blender (commit 7854bda, rc_blender.py: actor_model; hd_actors.py: Packs). The cinematic pieces
(Packs.resolve's cast matching, dl_frame and pose_samples) are not ported yet: they serve the cinematic clips, which
the schema's cameras and object animation can now carry (see docs/formats-rc.md).
"""
import hashlib
import re

from . import MALFORMED, neutral
from .binary import read, source
from .hd import Materials, _int, triangles
from .textures import TextureFolder

MISSING_TEXTURE = 0xFFFFFFFF   # rc-blender's placeholder for a texture a pack cannot supply


def actor_model(engine, ident, base=None, dl=False):
    """Decode one HD Moby. Returns a dict, or a text reason when the model is not in the supported layout."""
    if base is None:
        (table,) = read(engine, 0)
        if not table:
            return "no resident model table"
        (count,) = read(engine, table)
        models = dict(read(engine, table + 4 + 8 * i, "II") for i in range(count))
        base = models.get(ident)
    if not base:
        return "not in the model table"
    mesh, bones, low, matrices, hierarchy, scale = read(engine, base, "I4xBB10xII8xf")
    bones = bones or low
    if not mesh or not matrices or hierarchy - matrices != bones * (48 if dl else 64):
        return "unsupported header (mesh, bind or hierarchy layout)"
    batches, configs, v, indices, n, uvless, constant = read(engine, base + mesh, "I4xI4xIIHHH")
    if not n or not batches:
        return "no vertices or batches"
    points = [read(engine, base + v + i * 40, "8f8B") for i in range(n)]
    try:
        pairs = list(triangles(engine, "Actor", base + indices, 0, n, base + configs, batches))
    except ValueError as error:
        if uvless:
            # TODO(uvless group): mesh +0x1A counts 32-byte vertices after the 40-byte ones (position, normal,
            # weights at +24, bones at +28, no UV; sphere-mapped). rc-blender does not read them, so neither do we.
            return f"{error}; indices reach the 32-byte UV-less vertex group ({uvless} vertices), not read yet"
        raise
    if not pairs:
        return "no triangles"
    bind, raw_binds, raw_tree = [], [], []
    for j in range(bones):
        # Kept as stored: the rest matrix below is a float inverse, and dlhd's parent drops bit 7 of byte +15.
        raw_binds.append(read(engine, base + matrices + (48 if dl else 64) * j, "12f" if dl else "16f"))
        raw_tree.append(read(engine, base + hierarchy + 16 * j, "16s")[0])
        if dl:
            raw = read(engine, base + matrices + 48 * j, "12f")
            inv = [list(raw[i:i + 4]) for i in range(0, 12, 4)] + [[0.0, 0.0, 0.0, 1.0]]
            for row in range(3):
                inv[row][3] *= scale / 1024
            parent = read(engine, base + hierarchy + 16 * j + 15, "B")[0] & 127
        else:
            m = read(engine, base + matrices + 64 * j, "15f")
            inv = [[m[4 * column + row] for column in range(3)] + [m[12 + row] * scale / 1024] for row in range(3)]
            inv.append([0.0, 0.0, 0.0, 1.0])
            parent = read(engine, base + hierarchy + 16 * j + 14, "H")[0] // 64
        if (parent >= j and j) or abs(neutral.det3(inv)) < 1e-6:
            return f"bone {j}: parent {parent} or singular bind matrix"
        bind.append((parent if j else None, neutral.invert_affine(inv)))
    if not bones and any(pt[8:] != (255, 0, 0, 0, 0, 0, 0, 0) for pt in points):
        return "no bones but weighted vertices"
    if bones and any(w and k >= bones for pt in points for w, k in zip(pt[8:12], pt[12:])):
        return "a vertex weights a bone past the bone count"
    return {"points": points, "pairs": pairs, "bind": bind, "scale": scale, "base": base, "mesh": base + mesh,
            "uvless": uvless, "constant": constant, "raw_binds": raw_binds, "raw_tree": raw_tree}


def pack_models(index, get, level, key, engine):
    """[(uid, base, has textures, label suffix)] and (data, texture count, table, pixels) of one source blob."""
    if key == "engine":
        (table,) = read(engine, 0)
        rows = [read(engine, table + 4 + 8 * i, "II") for i in range(read(engine, table)[0])] if table else []
        return [(uid, base, True, "") for uid, base in rows], None
    if (level, key) not in index:
        known = sorted(k for n, k in index if n == level and re.fullmatch(r"mobyload\d+|gameplay_mission_classes\[\d+\]", k))
        raise ValueError(f"No pack {key} in level {level} (available: {', '.join(known) or 'none'})")
    data = bytes(get(index[level, key]))
    _n, nt, table, vram = read(data, 0, "4I")
    models = []
    if key.startswith("gameplay_mission_classes"):
        if (level, key + ".vram") not in index:
            raise ValueError(f"No {key}.vram beside the mission pack")
        pixels = bytes(get(index[level, key + ".vram"]))
        for j in range(read(data, 0)[0]):
            uid, base = read(data, 16 + 8 * j, "2I")
            if base:
                # One uid can appear once per bone count (rc-blender matches casts by (uid, bones)).
                models.append((uid, base, True, f"_b{read(data, base + 8, 'B')[0]}"))
    else:
        pixels = data[vram:]
        for j in range(read(data, 0)[0]):
            base, uid, flag = read(data, 16 + 12 * j, "3I")
            if base:
                models.append((uid, base, bool(flag), ""))
    return models, (data, nt, table, pixels)


def hd_actors(path, options):
    """Moby models of one HD level: pack=engine (default), mobyloadN or gameplay_mission_classes[N]; id selects one."""
    game = options["game"]
    dl = game == "dlhd"
    index, get = source(path)
    levels = sorted(n for n, name in index if name == "engine")
    if not levels:
        raise ValueError("No level engines found")
    level = _int(options, "level", levels[0])
    if (level, "engine") not in index or (level, "vram") not in index:
        raise ValueError(f"Level {level} has no engine and vram (available: {levels})")
    key = (options.get("pack") or "engine").lower()
    wanted = _int(options, "id")
    engine = bytes(get(index[level, "engine"]))
    vram = bytes(get(index[level, "vram"]))
    models, pack = pack_models(index, get, level, key, engine)
    folder = TextureFolder(options.get("texture_dir"), path, f"{game}_level{level:02d}")
    name = f"{game}_level{level:02d}_{re.sub(r'[^a-z0-9]+', '_', key).strip('_')}"
    scene = neutral.new_scene(name, "Z", 1.0)
    root = {"name": name, "properties": {
        "rc_reader": "rc.hd_actor", "rc_game": game, "rc_level": level, "rc_pack": key,
        "source_sha256": hashlib.sha256(pack[0] if pack else engine).hexdigest(),
        "rc_uv_convention": "v flipped: schema v = 1 - source v", "rc_winding": "source order, not re-wound",
        "rc_skin_weights": ("byte / 255 as stored, not renormalised (skin normalize false); the job's w0 = 0 -> 255 "
                            "fix-up is not applied "
                            "(vertices it would change: each mesh's w0_zero_vertices property; "
                            "mesh.<name>.w0_zero_vertices on the root for a mesh with no faces)"),
        "rc_texture_dir": str(folder.path)}}
    scene["objects"].append(root)
    prefix = "" if key == "engine" else re.sub(r"[^A-Za-z0-9]+", "_", key).strip("_") + "_"
    materials = Materials(scene, root, folder, engine, vram, game, prefix)
    blob = engine if pack is None else pack[0]
    built = 0
    for uid, base, has_textures, suffix in models:
        if wanted is not None and uid != wanted:
            continue
        label = f"{prefix}Actor_{uid}{suffix}"
        try:
            model = actor_model(blob, uid, base, dl)
        except (ValueError, *MALFORMED) as error:
            model = f"unreadable: {type(error).__name__} {error}"
        if isinstance(model, str):
            root["properties"][f"actor.{label}.skipped"] = model
            continue

        def material(idx, flags):
            if pack is None or idx >= 2 ** 31:
                return materials.get(idx, "Moby", flags)
            data, total, table, pixels = pack
            if not has_textures or idx >= total:
                root["properties"][f"actor.{label}.missing_texture"] = idx
                return materials.get(MISSING_TEXTURE, "Moby", flags)
            return materials.get(idx, "Moby", flags, (key, data, table + 36 * idx, pixels))

        add_model(scene, root, label, model, material)
        built += 1
    if not built:
        raise ValueError("No Moby model could be read" + (f" with id {wanted}" if wanted is not None else ""))
    root["properties"]["rc_count_actor"] = built
    return scene


def add_model(scene, root, label, model, material):
    scale, bind = model["scale"], model["bind"]
    skel_index, placed = None, None
    if bind:
        skel, placed = neutral.skeleton(label, [(f"joint_{j:03}", parent, rest) for j, (parent, rest) in enumerate(bind)])
        scene["skeletons"].append(skel)
        skel_index = len(scene["skeletons"]) - 1
    mesh = neutral.MeshBuilder(label + "_skin")
    # TODO(schema): skin fix-up. The RC1 SkinLightMoby job reads a first weight byte of 0 as 255 for every vertex
    # after the first (the fix-up runs on the next vertex; vertex 0 keeps 0). The raw bytes are kept here, so these
    # vertices get partial or no weights; their indices are listed for a consumer that applies the job's rule.
    w0_zero = [j for j, p in enumerate(model["points"]) if j and bind and p[8] == 0]
    for p in model["points"]:
        joints = weights = None
        if bind:
            pairs = [(w, k) for w, k in zip(p[8:12], p[12:]) if w]
            joints, weights = [placed[k] for _, k in pairs], [w / 255 for w, _ in pairs]
        mesh.vertex([x * scale for x in p[:3]], (p[6], p[7]), p[3:6], joints=joints, weights=weights)
    for face, tex, flags, batch, k in model["pairs"]:
        mesh.triangle(*face, material(tex, flags), f"b{batch}@{k}")
    built = mesh.build(skel_index)
    props = {"source": f"model={model['base']} mesh={model['mesh']} vertices={len(model['points'])} stride=40",
             # TODO(uvless group): mesh +0x1A and +0x1C, kept raw (see actor_model).
             "uvless_vertices": model["uvless"], "constant_colour_start": model["constant"]}
    if w0_zero:
        props["w0_zero_vertices"] = " ".join(str(j) for j in w0_zero)
    if mesh.degenerate:
        props["degenerate"] = mesh.degenerate_text()
    neutral.mesh_properties(root, mesh.name, built, props)
    if built is None:
        return
    scene["meshes"].append(built)
    obj = {"name": mesh.name, "mesh": len(scene["meshes"]) - 1, "parent": 0,
           "properties": {"rc_group": "Moby", "source_offset": model["base"], "rc_scale": scale}}
    if bind:
        scene["objects"].append({"name": label, "skeleton": skel_index, "parent": 0, "properties": {
            "rc_group": "Moby", "source_offset": model["base"], "rc_scale": scale,
            # Per bone, in source order: the bind matrix floats as stored (16, or 12 for dlhd) and the 16-byte
            # hierarchy record as hex (parent u16 at +14, or dlhd's byte +15 with its bit 7).
            "rc_bind_matrices": " ".join(neutral.floats(m) for m in model["raw_binds"]),
            "rc_hierarchy_records": " ".join(neutral.hexbytes(r) for r in model["raw_tree"])}})
        obj["armature"] = obj["parent"] = len(scene["objects"]) - 1
    else:
        obj["properties"]["rigid_actor"] = True
    scene["objects"].append(obj)

