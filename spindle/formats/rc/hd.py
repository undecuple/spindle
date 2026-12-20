"""rc.level for the four HD profiles (rc1, rc2, rc3, dlhd): terrain, Ties, Shrubs and their textures.

Adapted from rc-blender (commit 7854bda, rc_blender.py: PROFILES, geometry, triangles, dds, build_level). Field
meanings cross-checked against independent RC1 format notes (R0-R4, R8, R9 and a review of them). Fidelity changes
from rc-blender are listed in docs/formats-rc.md.
"""
import hashlib
import re

from . import neutral
from .binary import read, source
from .textures import DXT, TextureFolder, compressed_dds

# Level header offsets: tie block, shrub block, terrain pointer, texture table.
PROFILES = {
    "rc1": (0x1C, 0x2C, 0x3C, 0x54),
    "rc2": (0x1C, 0x2C, 0x3C, 0x54),
    "rc3": (0x1C, 0x2C, 0x3C, 0x54),
    "dlhd": (0x20, 0x34, 0x48, 0x60),
}

# Alpha test per draw kind (RC1 PPU emitters: ALPHA_FUNC GEQUAL; ties ref 0xFF, shrubs ref 0xBE).
# ASSUMPTION: the same refs in rc2, rc3 and dlhd. Terrain has no alpha in rc-blender's graph either.
ALPHA_REF = {"Tie": 0xFF, "Shrub": 0xBE}

# Terrain vertex colours are RGBA8 / 255, used linearly; the game reads 128 as about 1.0, a doubling the mesh's
# color_scale carries (ASSUMPTION: x2 of byte / 255, so 128 -> 1.004; byte / 128 would differ by 0.4 %).
TERRAIN_COLOR_SCALE = 2.0

# Batch flags bits 0-1 wrap S and bits 2-3 wrap T, as GCM codes: 1 WRAP, 2 MIRROR, 3 CLAMP (to edge). Code 0 is no GCM
# wrap value; ASSUMPTION: read as CLAMP (unverified against RSX), and the raw codes stay in the slot's source.
WRAP = {0: "CLAMP", 1: "REPEAT", 2: "MIRROR", 3: "CLAMP"}


def texture_slot(texture, flags):
    """The base-colour slot of an HD material: the scene texture, wrap per axis from the batch flags, raw codes kept."""
    s, t = flags & 3, (flags >> 2) & 3
    return {"texture": texture, "role": "base_color", "uv": 0, "wrap_s": WRAP[s], "wrap_t": WRAP[t],
            "name": "diffuse", "source": {"wrap_s": s, "wrap_t": t}}


def geometry(data, game, chunk=False):
    """Yield one dict per terrain chunk or placed Tie/Shrub model, in source order."""
    tie, shrub, terrain_field, _ = PROFILES[game]
    (terrain,) = read(data, 0 if chunk else terrain_field)
    if terrain:
        base, count = read(data, terrain, "I2xH")
        for i in range(count):
            row = base + i * 48
            batches, total, start, size, slot = read(data, row + 16, "IIHH6xH")
            if slot >= 4:
                raise ValueError("Unknown terrain buffer")
            vert, color, uv, faces = read(data, terrain + 8 + 4 * slot, "I12xI12xI12xI")
            yield dict(group="Terrain", ident=i, vertices=vert, uvs=uv, indices=faces, colors=color, first=start,
                       count=size, batches=batches, batch_count=total, record=row, placements=[(i, None, None)])
    if chunk:
        return
    for group, header in (("Tie", tie), ("Shrub", shrub)):
        models, count, instances, number = read(data, header, "4I")
        placements = {}
        for i in range(number):
            row = instances + i * 112
            (ident,) = read(data, row + 80)
            placements.setdefault(ident, []).append((i, read(data, row, "16f"), row))
        for i in range(count):
            row = models + i * 64
            (ident,) = read(data, row + 48, "H")
            placed = placements.pop(ident, [])
            vert, uv, faces, batches, size, total = read(data, row + 16, "4I4xIH")
            yield dict(group=group, ident=ident, vertices=vert, uvs=uv, indices=faces, colors=0, first=0, count=size,
                       batches=batches, batch_count=total, record=row, placements=placed)
        if placements:
            raise ValueError(f"Missing {group} models {list(placements)[:8]}")


def triangles(data, group, offset, first, count, table, total):
    """Yield (face, texture id, batch flags, batch, index position) for every triangle of every batch.

    Unlike rc-blender, nothing is dropped: degenerate and repeated triangles are kept (the caller sets degenerate ones
    aside for the schema), and a triangle repeated under another batch stays in both.
    """
    for j in range(total):
        if group == "Tie":
            tex, start, length = read(data, table + j * 24, "I4xII")
            (flags,) = read(data, table + j * 24 + 0x17, "B")
        else:
            tex, start, length, flags = read(data, table + j * 16, "IIIB")
        if length % 3:
            raise ValueError("Incomplete triangle")
        for k in range(start, start + length, 3):
            face = tuple(x - first for x in read(data, offset + 2 * k, "3H"))
            if min(face) < 0 or max(face) >= count:
                raise ValueError(f"Bad {group} index {face} for {count} vertices")
            yield face, tex, flags, j, k


def texture_entry(engine, idx, game):
    table, total = read(engine, PROFILES[game][3], "II")
    if idx >= total:
        raise ValueError(f"Missing texture {idx}")
    return table + 36 * idx


def dds(engine, vram, idx, game):
    off, fmt, w, h = read(engine, texture_entry(engine, idx, game), "I2xB17xHH")
    return compressed_dds(vram, off, fmt, w, h)


class Materials:
    """Schema materials and textures for HD batches, keyed by (texture id, draw kind, batch flags)."""

    def __init__(self, scene, root, folder, engine, vram, game, prefix=""):
        self.scene, self.props, self.folder = scene, root["properties"], folder
        self.engine, self.vram, self.game, self.prefix = engine, vram, game, prefix
        self.materials, self.textures, self.depth_write = {}, {}, {}

    def texture(self, idx, source=None):
        """Scene texture index of texture idx, or None when its format is not decoded.

        source: (blob name, blob, entry offset, pixels) for a texture of a Moby pack; default: the engine's texture
        table and the level's vram. Pack entries use the engine's 36-byte layout (ASSUMPTION for the depth-write byte).
        """
        if idx in self.textures:
            return self.textures[idx]
        name = f"{self.prefix}Texture_{idx:04d}"
        if source is None:
            source = ("engine", self.engine, texture_entry(self.engine, idx, self.game), self.vram)
        blob_name, blob, entry, pixels = source
        p = f"texture.{name}."
        self.props[p + "source"] = f"{blob_name} entry={entry}"
        self.props[p + "entry"] = neutral.hexbytes(read(blob, entry, "36s")[0])
        # RC1 PPU: depth write on iff entry byte +0x20 == 0xFF. The texture's materials carry it as depth_write.
        self.depth_write[idx] = read(blob, entry + 0x20, "B")[0] == 0xFF
        off, fmt, w, h = read(blob, entry, "I2xB17xHH")
        self.props[p + "format"] = fmt
        if fmt not in DXT:
            self.props[p + "unsupported_format"] = fmt
            self.textures[idx] = None
            return None
        path = self.folder.write(name + ".dds", compressed_dds(pixels, off, fmt, w, h))
        self.scene["textures"].append({"name": name, "path": path, "colorspace": "sRGB"})
        self.textures[idx] = len(self.scene["textures"]) - 1
        return self.textures[idx]

    def get(self, idx, kind, flags, source=None):
        key = (idx, kind, flags)
        if key in self.materials:
            return self.materials[key]
        mat = {"base_color": [1.0, 1.0, 1.0, 1.0], "roughness": 0.75, "properties": {}}
        if idx >= 0x80000000:
            signed = idx - 2 ** 32
            mat["name"] = f"{self.prefix}Special_{signed}_{kind}_{flags:02x}"
        else:
            mat["name"] = f"{self.prefix}Texture_{idx:04d}_{kind}_{flags:02x}"
            tex = self.texture(idx, source)
            if tex is not None:
                mat["textures"] = [texture_slot(tex, flags)]
            mat["depth_write"] = self.depth_write[idx]
        if kind in ALPHA_REF:
            # The game's test, as the schema states it: alpha >= ref / 255 (Ties 1.0, Shrubs 190/255).
            # Not represented: RC1 draws Ties a second time (func_0055AF80) for the translucent remainder with
            # blending (ASSUMPTION from the PPU notes), so partly transparent Tie texels are dropped here.
            mat["alpha_mode"], mat["alpha_compare"], mat["alpha_cutoff"] = "CLIP", "GEQUAL", ALPHA_REF[kind] / 255
        elif kind == "Moby":
            # RC1 moby emitter: BLEND_FUNC SRC_ALPHA, ONE_MINUS_SRC_ALPHA.
            mat["alpha_mode"] = "BLEND"
            mat["blend"] = {"mode": "ALPHA", "src": "SRC_ALPHA", "dst": "ONE_MINUS_SRC_ALPHA"}
        props = mat["properties"]
        props["texture_id"] = idx if idx < 0x80000000 else idx - 2 ** 32
        props["special"] = idx >= 0x80000000
        props["draw_kind"] = kind
        # The raw byte; its wrap bits are the texture slot's wrap_s / wrap_t (and its source) when there is a texture.
        props["batch_flags"] = flags
        self.scene["materials"].append(mat)
        self.materials[key] = len(self.scene["materials"]) - 1
        return self.materials[key]


def _int(options, key, default=None):
    value = options.get(key, default)
    if value is None or value == "":
        return default
    try:
        return int(str(value), 0)
    except ValueError:
        raise ValueError(f"option {key} must be a number, got {value!r}") from None


def hd_level(path, options):
    """Read one HD level (engine, vram and terrain chunks) into a neutral scene. Z up, source units."""
    game = options["game"]
    index, get = source(path)
    levels = sorted(n for n, name in index if name == "engine")
    if not levels:
        raise ValueError("No level engines found")
    level = _int(options, "level", levels[0])
    if (level, "engine") not in index or (level, "vram") not in index:
        raise ValueError(f"Level {level} has no engine and vram (available: {levels})")
    engine = bytes(get(index[level, "engine"]))
    vram = bytes(get(index[level, "vram"]))
    folder = TextureFolder(options.get("texture_dir"), path, f"{game}_level{level:02d}")
    scene = neutral.new_scene(f"{game}_level{level:02d}", "Z", 1.0)
    root = {"name": f"{game}_level{level:02d}", "properties": {
        "rc_reader": "rc.level", "rc_game": game, "rc_level": level,
        "engine_sha256": hashlib.sha256(engine).hexdigest(),
        "rc_uv_convention": "v flipped: schema v = 1 - source v",
        "rc_winding": "source order, not re-wound",
        "rc_vertex_colors": ("terrain RGBA8 / 255, linear (not sRGB-decoded); the game's x2 (128 reads as about 1.0) is "
                             "the mesh's color_scale, not applied to the colours"),
        "rc_texture_dir": str(folder.path)}}
    scene["objects"].append(root)
    materials = Materials(scene, root, folder, engine, vram, game)
    counts = {}
    # The base terrain is also in chunk0; later chunks hold their own buffers.
    extra = sorted((int(k[5:]), item) for (n, k), item in index.items()
                   if n == level and re.fullmatch(r"chunk[1-9]\d*", k))
    for chunk, data in [(0, engine)] + [(c, bytes(get(item))) for c, item in extra]:
        for rec in geometry(data, game, bool(chunk)):
            group = f"Terrain_{chunk}" if chunk else rec["group"]
            kind = rec["group"]
            if not rec["placements"]:
                key = f"rc_unplaced_{group.lower()}_models"
                root["properties"][key] = (root["properties"].get(key, "") + f" {rec['ident']}").strip()
                continue
            name = f"{group}_{rec['ident']:04d}"
            mesh = neutral.MeshBuilder(name)
            stride = 28 if kind == "Terrain" else 24
            s, n = rec["first"], rec["count"]
            for j in range(s, s + n):
                px, py, pz, nx, ny, nz = read(data, rec["vertices"] + j * stride, "6f")
                color = None
                if rec["colors"]:
                    color = [x / 255 for x in read(data, rec["colors"] + j * 4, "4B")]
                mesh.vertex((px, py, pz), read(data, rec["uvs"] + j * 8, "2f"), (nx, ny, nz), color)
            for face, tex, flags, batch, k in triangles(data, kind, rec["indices"], s, n, rec["batches"],
                                                        rec["batch_count"]):
                mesh.triangle(*face, materials.get(tex, kind, flags), f"b{batch}@{k}")
            built = mesh.build()
            if built is not None and "colors" in built:
                built["color_scale"] = TERRAIN_COLOR_SCALE
            # Write-back provenance: where the vertex, UV, colour and index data sit in the source blob.
            props = {"source": (f"blob={'engine' if not chunk else f'chunk{chunk}'} "
                                f"record={rec['record']} vertices={rec['vertices']} stride={stride} "
                                f"first={s} count={n} uvs={rec['uvs']} colors={rec['colors']} "
                                f"indices={rec['indices']} batches={rec['batches']} batch_count={rec['batch_count']}")}
            if mesh.degenerate:
                props["degenerate"] = mesh.degenerate_text()
            # Every triangle degenerate: no schema mesh, so the values go to the root (with no_faces), and each
            # placement stays as an empty object that keeps its transform, source matrix and offsets (rc_no_faces).
            neutral.mesh_properties(root, name, built, props)
            mesh_index = None
            if built is not None:
                scene["meshes"].append(built)
                mesh_index = len(scene["meshes"]) - 1
            for i, raw, row in rec["placements"]:
                obj = {"name": name if raw is None else f"{name}_{i:05d}", "parent": 0,
                       "properties": {"rc_group": group, "source_index": i, "model_id": rec["ident"]}}
                if mesh_index is None:
                    obj["properties"]["rc_no_faces"] = True
                else:
                    obj["mesh"] = mesh_index
                if raw is not None:
                    neutral.place(obj, neutral.affine(neutral.rows_from_row_vector(raw)))
                    obj["properties"]["source_offset"] = row
                    # The w lanes (+0x0C, +0x1C, +0x2C, +0x3C) are not part of the transform: kept here. The bytes are
                    # kept too: a Shrub's +0x3C is a u32 (vertex count << 16 | alpha), not a float, and a NaN bit
                    # pattern would not survive the float text.
                    obj["properties"]["source_matrix"] = neutral.floats(raw)
                    obj["properties"]["source_matrix_hex"] = neutral.hexbytes(read(data, row, "64s")[0])
                    if kind == "Shrub":
                        obj["properties"]["rc_shrub_word_3c"] = read(data, row + 0x3C)[0]
                    obj["properties"]["source_instance_tail"] = neutral.hexbytes(read(data, row + 64, "48s")[0])
                scene["objects"].append(obj)
                counts[group] = counts.get(group, 0) + 1
    if len(scene["objects"]) == 1:
        raise ValueError("Level has no supported geometry")
    for group, number in counts.items():
        root["properties"][f"rc_count_{group.lower()}"] = number
    return scene
