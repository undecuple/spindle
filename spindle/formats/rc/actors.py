"""rc.actor: skinned cinematic actor models (Mobys) of the six later profiles, with their skeletons.

Adapted from rc-blender (commit 7854bda, actors.py: weights, streams, parts, build). The cinematic root motion and
joint tracks (actors.actor_builder, poses.py) are not ported yet: they need the cinematic clips, which the schema's
cameras and object animation can now carry (see docs/formats-rc.md). For tods, the Mobys' inline animations are
decoded by tod_animations.py (ported from Insomniac_Blender).
"""
import math
from pathlib import Path

from . import MALFORMED, neutral
from .binary import read
from .ighw import Level
from .materials import LaterMaterials
from .textures import TextureFolder


def weights(data, offset, kind, palette):
    """[(bone, amount 0..255)] of one vertex. Kind 0: rigid, bone = palette[|tag| // 3] with tag % 3 == 1."""
    if kind == 0:
        tag = abs(read(data, offset + 6, "h")[0])
        if tag % 3 != 1 or tag // 3 >= len(palette):
            raise ValueError("Invalid rigid bone selector")
        return [(palette[tag // 3], 255)]
    if kind != 1:
        raise ValueError("Unknown vertex kind")
    slots = read(data, offset + 8, "4B")
    amounts = read(data, offset + 12, "4B")
    if sum(amounts) != 255:
        raise ValueError("Invalid skin weights")
    result = {}
    for slot, amount in zip(slots, amounts):
        if amount:
            if slot >= len(palette):
                raise ValueError("Skin slot outside the palette")
            bone = palette[slot]
            result[bone] = result.get(bone, 0) + amount
    return list(result.items())


def streams(level, asset, base):
    """(index buffer, vertex buffer) of a model."""
    if level.old:
        for ptr, section in zip(read(asset.data, base + 52, "2I"), (0x9100, 0x9000)):
            if ptr >> 31:
                start, _, size = level.vertices.section(section)
                yield level.vertices.data[start + (ptr & 0x7FFFFFFF):start + size]
            else:
                yield memoryview(level.pixels)[ptr:]
    else:
        for section in (0xE100, 0xE200):
            start, n, size = asset.section(section)
            yield asset.data[start:start + n * size]


def parts(level, asset, base):
    """Yield (positions, uvs, indices, shader, influences per vertex, provenance) per primitive of the default segments."""
    d = asset.data
    ib, vb = streams(level, asset, base)
    (scale,) = read(d, base + (60 if level.old else 112), "f")
    (count,) = read(d, base + 24, "H")
    (table,) = read(d, base + (40 if level.old else 36))
    (mask,) = read(d, base + (112 if level.old else 152), "Q")
    ids = asset.ids(0x5600) if not level.old else None
    for segment in range(count):
        if not (mask >> segment) & 1:
            continue
        first, n = read(d, table + segment * 8, "2I")
        for i in range(n):
            ix, v, sh, nv, np, kind, ni, pal = read(d, first + i * 64, "IIHHBB2xI12xI")
            palette = read(d, pal, f"{np}H")
            indices = read(ib, ix * 2, f"{ni}H")
            if ni % 3 or max(indices, default=-1) >= nv:
                raise ValueError("Invalid actor indices")
            verts, coords, influences = [], [], []
            for j in range(nv):
                off = v + j * (28 if kind else 20)
                verts.append(tuple(x * scale for x in read(vb, off, "3h")))
                u, t = read(vb, off + (16 if kind else 8), "2e")
                if not math.isfinite(u + t):
                    raise ValueError("Invalid actor UV")
                coords.append((u, t))
                influences.append(weights(vb, off, kind, palette))
            yield verts, coords, indices, sh if level.old else ids[sh], influences, (
                f"seg{segment}.{i}: v={v} kind={kind} nv={nv} index={ix} ni={ni} palette={pal}")


def actor_id(uid, old):
    """How an actor is named and recorded: the row index in decimal (tods, qfb), or the 64-bit uid in hex."""
    return str(uid) if old else f"{uid:x}"


def build(level, uid, materials, scene, root, label, animations=False, names=None):
    """Append one actor (armature object, then its skinned mesh object) to the scene.

    animations (tods only): also decode the Moby's inline animations (tod_animations.py) as skeleton animations.
    names: the player's DEBUG.DAT names (tod_names.DebugNames) or None.
    """
    asset, base = level.models[uid]
    d = asset.data
    (sk,) = read(d, base + (32 if level.old else 40))
    count, table, bind = read(d, sk, "H2xII")
    if not count:
        raise ValueError(f"Actor {label} has no bones")
    bones, flags = [], []
    for j in range(count):
        raw = read(d, bind + 64 * j, "16f")
        flag, parent = read(d, table + 8 * j, "Hh")
        bones.append((f"Joint_{j:03d}", parent if parent not in (-1, j) else None,
                      neutral.affine(neutral.rows_from_row_vector(raw))))
        flags.append(flag)
    skel, placed = neutral.skeleton(f"Actor_{label}", bones)
    scene["skeletons"].append(skel)
    skel_index = len(scene["skeletons"]) - 1
    mesh = neutral.MeshBuilder(f"Actor_{label}_Skin")
    sources = []
    for n, (verts, coords, indices, shader, influences, where) in enumerate(parts(level, asset, base)):
        offset = len(mesh.positions)
        for xyz, uv, inf in zip(verts, coords, influences):
            for bone, _ in inf:
                if bone >= count:
                    raise ValueError(f"Actor {label}: palette bone {bone} outside {count} bones")
            mesh.vertex(xyz, uv, joints=[placed[b] for b, _ in inf], weights=[w / 255 for _, w in inf])
        mat = materials.get(shader)
        for j in range(0, len(indices), 3):
            a, b, c = indices[j:j + 3]
            mesh.triangle(offset + a, offset + b, offset + c, mat, f"p{n}@{j}")
        sources.append(where)
    built = mesh.build(skel_index)
    if built is None:
        raise ValueError(f"Empty actor {label}")
    built["properties"] = {"source": "; ".join(sources)}
    if mesh.degenerate:
        built["properties"]["degenerate"] = mesh.degenerate_text()
    scene["meshes"].append(built)
    clips, clip_props = [], {}
    if animations:
        from .tod_animations import actor_animations
        rests = [matrix for _, _, matrix in bones]
        clips, clip_props = actor_animations(d, base, sk, count, [parent for _, parent, _ in bones],
                                             [name for name, _, _ in bones], rests, label)
    rig = {"name": f"Actor_{label}", "skeleton": skel_index, "parent": 0, "properties": {
        "rc_group": "Actor", "source_actor_id": str(uid) if level.old else f"{uid:016x}",
        "source_offset": base, "rc_skeleton_offset": sk,
        # TODO(schema): bone inherit-scale. Flags bit 0 set = the bone does not inherit its parent's scale.
        "rc_bone_flags": " ".join(str(f) for f in flags),
        "rc_bind_matrices": " ".join(neutral.floats(read(d, bind + 64 * j, "16f")) for j in range(count))}}
    if animations:
        rig["properties"]["rc_animation_count"] = len(clips)
        rig["properties"].update(clip_props)
        for clip in clips:
            scene["animations"].append({"skeleton": skel_index, **clip})
    if names is not None:
        table = names.prototype_names("moby", len(level.models))
        if table:
            rig["properties"]["source_name"] = table[uid]
    scene["objects"].append(rig)
    scene["objects"].append({"name": f"Actor_{label}_Skin", "mesh": len(scene["meshes"]) - 1,
                             "armature": len(scene["objects"]) - 1, "parent": len(scene["objects"]) - 1,
                             "properties": {"rc_group": "Actor"}})


def cinematic_ids(level):
    ids = []
    for _, resource in level.cinematics:
        for uid in resource.ids(0x17400):
            if uid not in ids:
                ids.append(uid)
    return ids


def later_actors(path, options):
    """Actor models of one later-game level cache. Option id: one model; actors=cinematic (default) or all."""
    game = options["game"]
    which = (options.get("actors") or "cinematic").lower()
    if which not in ("cinematic", "all"):
        raise ValueError("option actors must be cinematic or all")
    animations = (options.get("animations") or ("on" if game == "tods" else "off")).lower()
    if animations not in ("on", "off"):
        raise ValueError("option animations must be on or off")
    if animations == "on" and game != "tods":
        raise ValueError("option animations: inline Moby animations are read for tods only")
    animations = animations == "on"
    names = None
    if game == "tods":
        from .tod_names import load_debug_names
        names = load_debug_names(options, path)
    # With id, the cinematics are not needed (and a malformed one must not stop a single-model read).
    level = Level(path, game, clips=which == "cinematic" and not options.get("id"), models=True)
    if options.get("id"):
        try:
            wanted = [int(str(options["id"]), 0)]
        except ValueError:
            raise ValueError(f"option id must be a number, got {options['id']!r}") from None
    elif which == "cinematic":
        wanted = cinematic_ids(level)
    else:
        wanted = list(level.models)
    folder = TextureFolder(options.get("texture_dir"), path, f"{game}_{Path(path).resolve().parent.name}")
    scene = neutral.new_scene(f"{game}_actors", "Y", level.units)
    root = {"name": f"{game}_actors", "properties": {
        "rc_reader": "rc.actor", "rc_game": game, "meters_per_unit": level.units, "source_axes": "Y up",
        "rc_uv_convention": "v flipped: schema v = 1 - source v", "rc_winding": "source order, not re-wound",
        "rc_skin_weights": "byte / 255 as stored, not renormalised (skin normalize false)",
        "rc_animations": "inline Moby animations, pose values in each bone's rest frame" if animations else "not read",
        "rc_texture_dir": str(folder.path)}}
    scene["objects"].append(root)
    materials = LaterMaterials(scene, root, folder, level)
    built = 0
    for uid in wanted:
        label = actor_id(uid, level.old)
        if uid not in level.models:
            root["properties"][f"actor.{label}.missing"] = True
            continue
        mark = (len(scene["skeletons"]), len(scene["meshes"]), len(scene["objects"]), len(scene["animations"]))
        try:
            build(level, uid, materials, scene, root, label, animations, names)
            built += 1
        except (ValueError, *MALFORMED) as error:
            # One undecodable model is recorded, not fatal; its partial entries are removed.
            del scene["skeletons"][mark[0]:], scene["meshes"][mark[1]:], scene["objects"][mark[2]:]
            del scene["animations"][mark[3]:]
            reason = str(error) if isinstance(error, ValueError) else f"unreadable: {type(error).__name__} {error}"
            root["properties"][f"actor.{label}.skipped"] = reason
    if not built:
        raise ValueError("No actor model could be read" + (" (no cinematic actors)" if not wanted else ""))
    if names is not None:
        names.record(root["properties"])
    root["properties"]["rc_count_actor"] = built
    return scene
