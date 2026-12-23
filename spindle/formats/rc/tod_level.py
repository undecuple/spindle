# Ported from Insomniac_Blender (Insomniac Asset IO), https://github.com/Tzeentchnet/Insomniac_Blender,
# release 0.7.9 (commit 8e44152): insomniac_asset_io/games/ratchet_tod/reader.py (read_tie's lightmap-UV stream,
# _tie_lightmap_uvs, _lightmap_infos, read_zones' Tie lightmap fields and foliage placements, _read_terrain's UFrag
# fields, read_shrub, read_foliage, _read_shrub_instances, read_gameplay_regions' Moby placements and the DEBUG.DAT
# name pairing), insomniac_asset_io/games/ratchet_tod/uv_animations.py (parse_uv_animations) and
# insomniac_asset_io/games/resistance_2/reader.py (_decode_foliage_sprite_mesh, _matrix_from_zyx), with read_shader's
# Tools of Destruction shader constants (docs/formats/ratchet_tod.md, "Shaders and textures").
# Copyright (C) Insomniac Asset IO contributors.
# SPDX-License-Identifier: GPL-3.0-or-later
# Insomniac Asset IO is free software licensed under the GNU General Public License, version 3 or (at your option)
# any later version. The original files carry no per-file header; these lines restate the project's own licence
# statement (its LICENSE file and blender_manifest.toml).
#
# Changes for Spindle: standard library only; source units kept (yards; Insomniac_Blender converts to metres); values
# the schema has no field for are kept raw in properties; lightmap textures are written to the texture folder and
# listed, not composited (no Blender node graphs or drivers); a malformed optional part (UV animations, the lightmap
# pool or one lightmap, Shrubs, Foliage, cubemaps, gameplay Mobys) is recorded as <part>.error on the root and
# skipped, as Insomniac_Blender warns and skips, so the Ties and terrain still import.
"""Tools of Destruction additions to rc.level (main.dat of level_cached.psarc). See docs/formats-rc.md.

- Baked lightmaps: the 0x5400 pool of 0x20-byte texture descriptors (light colour; 0x5410 holds the direction pool,
  not read). A Tie placement's u16 at +0x5A and a UFrag's u16 at +0x4E index the pool (0xFFFF: unlit). UFrag
  lightmap UVs are the vertex's half2 at +0x0C; a Tie mesh's are a half2 stream after the Tie's 0x14-stride vertex
  block, gated by the mesh's +0x0E byte and indexed by its +0x06 u16.
- Animated UVs: section 0x5C00, a 0x20-byte header of three counts (UFrag, Tie, Moby records) and 0x40-byte records.
- Shrubs: 0x30-byte descriptors in 0xB100 (14-byte vertices, int16 positions / 256), placed by the clustered
  container in 0x9540.
- Foliage: 0xB0-byte descriptors in 0xA200 (half-float branch meshes and sprite cards), placed by 0x9340 rows.
- Gameplay Mobys: 0x48-byte rows of gameplay.dat 0x7340 (position, ZYX Euler rotation, uniform scale, Moby index),
  with their class number from the record's class block; names from the player's DEBUG.DAT files (tod_names.py).
"""
import math

from . import MALFORMED, neutral
from .binary import read
from .textures import compressed_dds, png, swizzled_rgba

NO_LIGHTMAP = 0xFFFF
LOCAL = 1
UV_ANIMATION = 0x5C00
UV_FRAMES_PER_SECOND = 60.0
KINDS = {1: "ufrag", 0: "tie", 2: "moby", 3: "moby"}
SHRUB, SHRUB_PLACEMENTS, FOLIAGE, FOLIAGE_PLACEMENTS = 0xB100, 0x9540, 0xA200, 0x9340
MAX_SHRUB_CLASSES = 32
MAX_INSTANCES = 1_000_000
MAX_INDICES = 10_000_000


def reason(error):
    """The text recorded for a malformed optional part: a ValueError's message, or the low-level error named."""
    return str(error) if isinstance(error, ValueError) else f"unreadable: {type(error).__name__} {error}"


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def stride(main, kind, width, label):
    """(start, count) of a record section that must have the given stride, or None when absent."""
    if kind not in main.sections:
        return None
    start, count, actual = main.sections[kind]
    if actual != width:
        raise ValueError(f"{label} section {kind:x} has stride {actual:#x}; expected {width:#x}")
    return start, count


def linear_rgba(pixels, off, fmt, w, h):
    """Linear (row-major) texels of the later-game codes 3, 4, 5 and 11 as top-origin RGBA8 rows."""
    size = 4 if fmt == 5 else 2
    if off + w * h * size > len(pixels):
        raise ValueError("Bad texture extent")
    if w < 1 or h < 1 or w & (w - 1):
        raise ValueError("Unsupported linear texture width")
    # The swizzled decoder's texel rules on one row at a time: a w x 1 strip's Morton order is plain order.
    return b"".join(swizzled_rgba(pixels, off + y * w * size, fmt, w, 1) for y in range(h))


def descriptor_image(pixels, offset, gcm, w, h):
    """("dds" | "png", bytes) of one GCM texture descriptor's top mip, or None for a format not decoded.

    gcm: the descriptor's GCM format byte (bit 0x20 linear, bit 0x40 normalisation; low nibble the later-game code).
    """
    code, linear = gcm & 0x0F, bool(gcm & 0x20)
    if code in (6, 7, 8):
        return "dds", compressed_dds(pixels, offset, 128 + code, w, h)
    if code in (3, 4, 5, 11):
        rgba = linear_rgba(pixels, offset, code, w, h) if linear else swizzled_rgba(pixels, offset, code, w, h)
        return "png", png(w, h, rgba)
    return None


USE_BITS = ((0x01, "parallax"), (0x02, "packed"), (0x04, "cube_reflection"), (0x08, "normal_map"),
            (0x10, "detail_map"))


def shader_constants(data, p):
    """Decoded Tools of Destruction shader values (record at p, 0x80 bytes) for the material's properties.

    +0x10 is the Tie use-bits byte the Tie renderer picks a fragment shader with (0x01 parallax, 0x04 cube
    reflection, 0x08 normal map, 0x10 detail map; 0x02 only occurs with a packed texture; the whole byte is kept in
    tod_use_bits_value, so bits 0x20-0x80, which have no name, are not lost); +0x12 and +0x13 are
    unknown control bytes; +0x30 is Tie shader constant group 1, +0x40 the reflection tint, +0x50 the parallax scale,
    the parallax bias and the detail-map UV tiling (ReLunacy's reading, as Insomniac_Blender records it). None is
    composited: the Tools of Destruction detail and parallax graphs are not verified.
    """
    bits, _, controls = read(data, p + 0x10, "BBH")
    return {"tod_use_bits": " ".join(name for bit, name in USE_BITS if bits & bit) or "none",
            "tod_use_bits_value": f"{bits:02x}",
            "tod_control_bytes": f"{controls:04x}",
            "tod_constants_1": neutral.floats(read(data, p + 0x30, "4f")),
            "tod_reflection_tint": neutral.floats(read(data, p + 0x40, "4f")),
            "tod_parallax_scale": read(data, p + 0x50, "f")[0], "tod_parallax_bias": read(data, p + 0x54, "f")[0],
            "tod_detail_tiling": read(data, p + 0x58, "f")[0]}


def uv_animations(main):
    """{"ufrag": {ordinal: anim}, "tie": {(class, first vertex): anim}, "moby": {(class, vertex offset): anim}}.

    anim: (scroll u, scroll v in UV units per second, rotation in radians per 60 Hz frame, record offset), as stored.
    The game adds the rotation to an angle each frame and applies rows (cos, sin) / (-sin, cos) about UV (0, 0): a
    rotation by -angle (Insomniac_Blender's reading; the 60 Hz rate is ReLunacy's).
    """
    result = {"ufrag": {}, "tie": {}, "moby": {}}
    if UV_ANIMATION not in main.sections:
        return result
    start, count, width = main.sections[UV_ANIMATION]
    size = count * width
    if size < 0x20:
        raise ValueError("UV animation header is truncated")
    counts = read(main.data, start, "3I")
    if 0x20 + sum(counts) * 0x40 > size:
        raise ValueError(f"UV animation counts {counts} exceed the section")
    expected = ["ufrag"] * counts[0] + ["tie"] * counts[1] + ["moby"] * counts[2]
    for i, family in enumerate(expected):
        base = start + 0x20 + i * 0x40
        tag, _, owner = read(main.data, base, "3H")
        if KINDS.get(tag >> 12) != family:
            raise ValueError(f"UV animation record {i} has tag {tag:#06x} in the {family} block")
        (first,) = read(main.data, base + 8)
        scroll_u, scroll_v, rotation = read(main.data, base + 0x10, "3f")
        if not all(math.isfinite(v) for v in (scroll_u, scroll_v, rotation)):
            raise ValueError(f"UV animation record {i} is not finite")
        if not (scroll_u or scroll_v or rotation):
            continue
        key = owner if family == "ufrag" else (owner, first)
        result[family].setdefault(key, (scroll_u, scroll_v, rotation, base))
    return result


def animation_text(anim):
    u, v, rotation, base = anim
    return (f"scroll_u={u:.9g} scroll_v={v:.9g} rotation_per_frame={rotation:.9g} "
            f"(radians per {UV_FRAMES_PER_SECOND:g} Hz frame, applied as -angle) record={base}")


class TodLevel:
    """The Tools of Destruction parts rc.level adds to the scene, beside the shared later-profile reader."""

    def __init__(self, level, scene, root, folder, names=None, classes=None):
        self.level, self.scene, self.root, self.folder = level, scene, root, folder
        self.names, self.classes = names, classes
        self.props = root["properties"]
        self.main = level.zones[0]
        self.uv = self.optional("uv_animations", lambda: uv_animations(self.main),
                                {"ufrag": {}, "tie": {}, "moby": {}})
        self.lightmap_textures = {}
        self.pool = self.main.sections.get(0x5400)
        if self.pool and self.pool[2] != 0x20:
            self.props["lightmaps.error"] = f"Lightmap record stride is {self.pool[2]:#x}; expected 0x20"
            self.pool = None

    def optional(self, part, read_part, fallback=None):
        """read_part()'s result, or fallback with <part>.error on the root when the part is malformed.

        Objects and meshes the part added before the error are removed; materials and textures stay (they are shared
        through the material caches and are valid on their own).
        """
        mark = (len(self.scene["objects"]), len(self.scene["meshes"]))
        try:
            return read_part()
        except (ValueError, *MALFORMED) as error:
            del self.scene["objects"][mark[0]:], self.scene["meshes"][mark[1]:]
            self.props[f"{part}.error"] = reason(error)
            return fallback

    # DEBUG.DAT names (only tables whose count equals the records decoded).
    def count(self, kind):
        return self.main.sections.get(kind, (0, 0, 1))[1]

    def prototype_name(self, kind, section, index):
        if self.names is None:
            return None
        names = self.names.prototype_names(kind, self.count(section))
        return names[index] if names else None

    def instance_name(self, obj, family, index, expected):
        if self.names is None:
            return
        names = self.names.instance_names(family, expected)
        if names:
            name, guid, zone = names[index]
            obj["properties"].update(source_name=name, source_guid=guid, source_zone=zone)

    def name_materials(self):
        """Shader names and texture source paths from DEBUG.DAT 0x5D00 on the shader materials."""
        if self.names is None:
            return
        shaders = self.names.shader_names(self.count(0x5000))
        for mat in self.scene["materials"]:
            props = mat.get("properties", {})
            if shaders and "shader_id" in props and int(props["shader_id"], 16) < len(shaders):
                name, paths = shaders[int(props["shader_id"], 16)]
                props["source_name"] = name
                props["source_texture_paths"] = " | ".join(paths)

    # Lightmaps.
    def lightmap(self, index):
        """Name of the scene texture holding pool entry index (written once), or None when it cannot be decoded."""
        if index not in self.lightmap_textures:
            self.lightmap_textures[index] = self.lightmap_texture(index)
        return self.lightmap_textures[index]

    def lightmap_texture(self, index):
        if self.pool is None and "lightmaps.error" in self.props:
            return None                                     # the pool is unreadable: the index alone is kept
        if self.pool is None or index >= self.pool[1]:
            self.props[f"lightmap.{index}.missing"] = True
            return None
        p = self.pool[0] + index * 0x20
        offset, mips, word = read(self.main.data, p, "IHH")
        w, h = read(self.main.data, p + 0x18, "HH")
        gcm = (word >> 8) & ~0x40
        key = f"lightmap.{index}"
        self.props[f"{key}.entry"] = bytes(self.main.data[p:p + 0x20]).hex()
        self.props[f"{key}.format"] = gcm
        if word & 3 != LOCAL:
            self.props[f"{key}.not_local"] = True           # payload in main memory: not located
            return None
        try:
            image = descriptor_image(self.level.pixels, offset & 0x7FFFFFFF, gcm, w, h)
        except (ValueError, *MALFORMED) as error:
            self.props[f"{key}.error"] = reason(error)       # one undecodable lightmap: recorded, not fatal
            return None
        if image is None:
            self.props[f"{key}.unsupported_format"] = gcm
            return None
        kind, payload = image
        name = f"LM_{index:04d}"
        path = self.folder.write(f"{name}.{kind}", payload)
        self.scene["textures"].append({"name": name, "path": path, "colorspace": "sRGB"})
        return name

    def place_lightmap(self, obj, index, scale=None):
        """Record a placement's lightmap (TODO(schema): lightmaps: no per-object texture binding)."""
        if index == NO_LIGHTMAP:
            return
        obj["properties"]["lightmap_index"] = index
        if scale is not None:
            obj["properties"]["lightmap_scale"] = scale       # +0x60, unproven; kept, not applied
        texture = self.lightmap(index)
        if texture:
            obj["properties"]["lightmap_texture"] = texture

    # Ties.
    def tie_parts(self, uid):
        """[(first vertex, vertex count, lightmap-UV half2 index or None)] of the parts Level.tie yields."""
        table, number, base = read(self.main.data, uid, "I11xB4xI")
        rows = []
        for i in range(number):
            p = table + i * 64
            index, first, stream, nv, ni = read(self.main.data, p, "IHHH6xI")
            gate = read(self.main.data, p + 0x0E, "B")[0]
            rows.append((first, nv, ni, stream if gate else None))
        end = max(((first + nv) * 0x14 for first, nv, _, _ in rows), default=0)
        return base, end, [(first, nv, uv) for first, nv, ni, uv in rows if nv and ni]

    def tie_mesh(self, mesh, props, uid):
        """Add a Tie's lightmap UVs (second UV layer) and UV animations to its built mesh or its properties."""
        base, end, parts = self.tie_parts(uid)
        section = self.main.sections.get(0x3400)
        if section and not section[2]:
            raise ValueError("Tie table (section 3400) has rows of 0 bytes")
        tie_class = (uid - section[0]) // section[2] if section else None
        vbase, _, vsize = self.level.vertices.section(0x9000)
        layer, used, rejected, animated = [], [], [], []
        for n, (first, nv, uv) in enumerate(parts):
            coords = None
            if uv is not None:
                at = base + end + uv * 4
                if at + nv * 4 <= vsize:
                    coords = [read(self.level.vertices.data, vbase + at + 4 * j, "2e") for j in range(nv)]
                    flat = [c for pair in coords for c in pair]
                    # Insomniac_Blender's plausibility check: the stream location is inferred, so implausible
                    # values (outside -0.01..1.01 or not finite) mean no lightmap UVs for that part.
                    if not all(math.isfinite(c) for c in flat) or min(flat) < -0.01 or max(flat) > 1.01:
                        coords = None
                if coords is None:
                    rejected.append(str(n))
                else:
                    used.append(str(n))
            layer += [[float(u), 1.0 - float(v)] for u, v in coords] if coords else [[0.0, 1.0]] * nv
            anim = self.uv["tie"].get((tie_class, first))
            if anim:
                animated.append(f"p{n}: {animation_text(anim)}")
        if used and mesh is not None:
            mesh["uvs"].append(layer)
        if used:
            props["lightmap_uv_parts"] = " ".join(used)
        if rejected:
            props["lightmap_uv_rejected"] = " ".join(rejected)
        if animated:
            props["uv_animation"] = "; ".join(animated)
        name = self.prototype_name("tie", 0x3400, tie_class) if tie_class is not None else None
        if name:
            props["source_name"] = name

    def tie_object(self, obj, index, row):
        lightmap, = read(self.main.data, row + 0x5A, "H")
        scale, = read(self.main.data, row + 0x60, "f")
        self.place_lightmap(obj, lightmap, scale)
        self.instance_name(obj, "tie", index, self.count(0x9240))

    # UFrags (terrain).
    def terrain(self, obj, mesh, props, index, row):
        """UFrag id, lightmap index and UVs (second layer, vertex +0x0C) and UV animation of one terrain row."""
        obj["properties"]["ufrag_id"] = f"{read(self.main.data, row, 'Q')[0]:016x}"
        obj["properties"]["cubemap_index"] = read(self.main.data, row + 0x59, "B")[0]   # selects a 0x5920 cube
        lightmap, = read(self.main.data, row + 0x4E, "H")
        anim = self.uv["ufrag"].get(index)
        if anim:
            props["uv_animation"] = animation_text(anim)
        if lightmap == NO_LIGHTMAP:
            return
        v, = read(self.main.data, row + 0x44, "I")
        nv, = read(self.main.data, row + 0x4A, "H")
        vbase = self.level.vertices.section(0x9000)[0]
        coords = [read(self.level.vertices.data, vbase + v + 24 * j + 12, "2e") for j in range(nv)]
        if all(math.isfinite(c) for pair in coords for c in pair):
            if mesh is not None:
                mesh["uvs"].append([[float(u), 1.0 - float(t)] for u, t in coords])
            props["lightmap_uv"] = "uv layer 1, from vertex +0x0C"
        else:
            props["lightmap_uv_rejected"] = True
        self.place_lightmap(obj, lightmap)

    # Mesh helper shared by Shrubs and Foliage.
    def add_mesh(self, builder, props):
        """Index of the built mesh, or None when no face survives (its properties then go to the root)."""
        mesh = builder.build()
        neutral.mesh_properties(self.root, builder.name, mesh, props)
        if mesh is None:
            return None
        self.scene["meshes"].append(mesh)
        return len(self.scene["meshes"]) - 1

    def place(self, obj, mesh_index):
        if mesh_index is None:
            obj["properties"]["rc_no_faces"] = True
        else:
            obj["mesh"] = mesh_index
        self.scene["objects"].append(obj)

    # Shrubs.
    def shrub_mesh(self, offset, materials):
        vertex, index, count = read(self.main.data, offset, "3I")
        (shader,) = read(self.main.data, offset + 0x20, "H")
        if count > MAX_INDICES or count % 3:
            raise ValueError(f"Shrub {offset:x}: index count {count} is not a triangle list")
        builder = neutral.MeshBuilder(f"Shrub_{offset:x}")
        props = {"source": f"vertex={vertex} index={index} count={count} shader={shader}"}
        if not count:
            props["no_indices"] = True
            return self.add_mesh(builder, props)
        vbase, _, vsize = self.level.vertices.section(0x9000)
        ibase, _, isize = self.level.vertices.section(0x9100)
        if index * 2 + count * 2 > isize:
            raise ValueError(f"Shrub {offset:x}: index buffer overrun")
        indices = read(self.level.vertices.data, ibase + index * 2, f"{count}H")
        vertices = max(indices) + 1
        if vertex + vertices * 0x0E > vsize:
            raise ValueError(f"Shrub {offset:x}: vertex buffer overrun")
        for j in range(vertices):
            x, y, z, _, u, v = read(self.level.vertices.data, vbase + vertex + 0x0E * j, "3hH2e")
            if not math.isfinite(u + v):
                raise ValueError(f"Shrub {offset:x}: texture coordinates are not finite")
            builder.vertex((x / 256, y / 256, z / 256), (u, v))
        material = materials.get(shader)
        for k in range(0, count, 3):
            builder.triangle(*indices[k:k + 3], material, f"@{k}")
        if builder.degenerate:
            props["degenerate"] = builder.degenerate_text()
        name = self.prototype_name("shrub", SHRUB, (offset - self.main.sections[SHRUB][0]) // 0x30)
        if name:
            props["source_name"] = name
        return self.add_mesh(builder, props)

    def shrubs(self, materials):
        """Shrub meshes and their clustered placements; returns the number of placements."""
        models = stride(self.main, SHRUB, 0x30, "Shrub")
        if SHRUB_PLACEMENTS not in self.main.sections:
            return 0
        base, containers, length = self.main.sections[SHRUB_PLACEMENTS]
        if containers != 1 or length < 0x60:
            raise ValueError("Expected one Shrub placement container")
        count, table, clusters, cluster_table = read(self.main.data, base, "4I")
        if count > MAX_INSTANCES or clusters > MAX_INSTANCES:
            raise ValueError("Unreasonable Shrub placement counts")
        if table + count * 0x40 > length or cluster_table + clusters * 0x60 > length:
            raise ValueError("Shrub placement tables overrun their container")
        offsets = [models[0] + 0x30 * i for i in range(models[1])] if models else []
        if len(offsets) > MAX_SHRUB_CLASSES:
            raise ValueError(f"Shrub clusters address at most {MAX_SHRUB_CLASSES} classes, found {len(offsets)}")
        meshes, seen, order = {}, [False] * count, 0
        for c in range(clusters):
            cluster = base + cluster_table + 0x60 * c
            ranges = [r for r in (read(self.main.data, cluster + 0x40 + 2 * i, "2B") for i in range(4)) if r[0]]
            (bits,) = read(self.main.data, cluster + 0x4C)
            (first,) = read(self.main.data, cluster + 0x54, "H")
            # Set class bits are taken from high to low and paired with the populated ranges.
            classes = [i for i in range(MAX_SHRUB_CLASSES - 1, -1, -1) if bits >> i & 1]
            if len(ranges) != len(classes):
                raise ValueError(f"Shrub cluster {c} has {len(ranges)} ranges for {len(classes)} classes")
            for shrub, (number, start) in zip(classes, ranges):
                if shrub >= len(offsets):
                    raise ValueError(f"Shrub cluster {c} references missing class {shrub}")
                if first + start + number > count:
                    raise ValueError(f"Shrub cluster {c} range is out of bounds")
                if shrub not in meshes:
                    meshes[shrub] = self.shrub_mesh(offsets[shrub], self.materials)
                for k in range(number):
                    instance = first + start + k
                    if seen[instance]:
                        raise ValueError(f"Shrub instance {instance} is referenced more than once")
                    seen[instance] = True
                    at = base + table + instance * 0x40
                    position = read(self.main.data, at, "3f")
                    (scale,) = read(self.main.data, at + 0x0C, "f")
                    row_x, row_y = read(self.main.data, at + 0x10, "3f"), read(self.main.data, at + 0x20, "3f")
                    if not all(math.isfinite(v) for v in (*position, scale, *row_x, *row_y)):
                        raise ValueError(f"Shrub instance {instance} transform is not finite")
                    # Two basis rows are stored; the third is their cross product. Columns = rows x scale.
                    rows = (row_x, row_y, cross(row_x, row_y))
                    matrix = [[rows[c2][r] * scale for c2 in range(3)] + [position[r]] for r in range(3)]
                    obj = {"name": f"Shrub_0_{order:05d}", "parent": 0, "properties": {
                        "rc_group": "Shrub", "source_index": order, "model_id": f"{offsets[shrub]:x}",
                        "shrub_class": shrub, "cluster": c, "source_instance": instance, "source_offset": at,
                        "source_instance_hex": neutral.hexbytes(self.main.data[at:at + 0x40])}}
                    neutral.place(obj, matrix + [[0.0, 0.0, 0.0, 1.0]])
                    self.place(obj, meshes[shrub])
                    order += 1
        if not all(seen):
            raise ValueError(f"Shrub instance {seen.index(False)} is not referenced by a cluster")
        # DEBUG.DAT's Shrub instance names follow the decoded cluster order.
        placed = [o for o in self.scene["objects"] if o["properties"].get("rc_group") == "Shrub"]
        for i, obj in enumerate(placed):
            self.instance_name(obj, "shrub", i, order)
        return order

    # Foliage.
    def foliage_material(self, ordinal, materials):
        """A material for a foliage descriptor's texture ordinal (0x5200 index): its texture, masked, double-sided."""
        key = ("foliage", ordinal)
        if key in materials.materials:
            return materials.materials[key]
        start, count, width = self.main.section(0x5200)
        if ordinal >= count:
            raise ValueError(f"Foliage texture index {ordinal} is outside the {count}-record texture table")
        tex = start + ordinal * width
        props = {"foliage_texture_index": ordinal, "texture_id": f"{tex:x}"}
        # ASSUMPTION: cutoff 0.5 (Insomniac_Blender's masked alpha; the game's alpha reference is not known).
        mat = {"name": f"Foliage_T{ordinal:04d}", "base_color": [1.0, 1.0, 1.0, 1.0], "alpha_mode": "CLIP",
               "alpha_cutoff": 0.5, "double_sided": True, "properties": props}
        image = materials.load(tex, False)
        if image is None:
            props["unsupported_format"] = self.level.textures[tex][2]
        else:
            mat["textures"] = [{"texture": image, "role": "base_color", "uv": 0, "name": "Diffuse",
                                "source": {"texture_key": f"{tex:x}"}}]
        self.scene["materials"].append(mat)
        materials.materials[key] = len(self.scene["materials"]) - 1
        return materials.materials[key]

    def foliage_mesh(self, offset, materials):
        d = self.main.data
        vbase, _, vsize = self.level.vertices.section(0x9000)
        ibase, _, isize = self.level.vertices.section(0x9100)
        (ordinal,) = read(d, offset + 0x08)
        (branch,) = read(d, offset + 0x18)
        sprite, center, used = read(d, offset + 0x40, "3I")
        lods = [read(d, offset + 0x20 + 8 * i, "IHH") for i in range(4)]
        ranges = [read(d, offset + 0x50 + 8 * i, "HHf") for i in range(5)]
        builder = neutral.MeshBuilder(f"Foliage_{offset:x}")
        props = {"source": f"branch={branch} sprite={sprite} center={center} used_lods={used} texture={ordinal}",
                 "branch_lods": " ".join(f"{i}:{n}" for i, n, _ in lods),
                 "card_lods": " ".join(f"{b}-{e}@{t:.9g}" for b, e, t in ranges)}
        material = None
        if branch and sprite < branch:
            raise ValueError(f"Foliage {offset:x}: sprite offset precedes branch data")
        if branch and sprite > branch:
            if (sprite - branch) % 0x14 or sprite > vsize:
                raise ValueError(f"Foliage {offset:x}: bad branch vertex range")
            lod = next(((i, n) for i, n, _ in lods if n), None)
            if lod is not None:
                index, n = lod
                if index * 2 + n * 2 > isize or n % 3:
                    raise ValueError(f"Foliage {offset:x}: bad branch index range")
                indices = read(self.level.vertices.data, ibase + index * 2, f"{n}H")
                vertices = (sprite - branch) // 0x14
                if max(indices) >= vertices:
                    raise ValueError(f"Foliage {offset:x}: branch index exceeds {vertices} vertices")
                for j in range(vertices):
                    x, y, z, _, u, v = read(self.level.vertices.data, vbase + branch + 0x14 * j, "6e")
                    if not all(math.isfinite(c) for c in (x, y, z, u, v)):
                        raise ValueError(f"Foliage {offset:x}: branch vertices are not finite")
                    builder.vertex((x, y, z), (u, v))
                material = self.foliage_material(ordinal, materials)
                for k in range(0, n, 3):
                    builder.triangle(*indices[k:k + 3], material, f"branch@{k}")
                props["branch"] = f"lod indices {index}+{n}, {vertices} vertices"
        if used:
            begin, end, _ = ranges[0]
            if begin != end:
                if begin > end or begin % 4 or end % 4:
                    raise ValueError(f"Foliage {offset:x}: card range [{begin}, {end}) is not quad-aligned")
                if sprite + end * 8 > vsize or center + (end // 4) * 8 > vsize:
                    raise ValueError(f"Foliage {offset:x}: card buffer overrun")
                first = len(builder.positions)
                material = self.foliage_material(ordinal, materials)
                for q in range(begin // 4, end // 4):
                    cx, cy, cz = read(self.level.vertices.data, vbase + center + 8 * q, "3e")
                    for k in range(4):
                        sx, sy, u, v = read(self.level.vertices.data, vbase + sprite + 8 * (4 * q + k), "4e")
                        if not all(math.isfinite(c) for c in (cx, cy, cz, sx, sy, u, v)):
                            raise ValueError(f"Foliage {offset:x}: card vertices are not finite")
                        builder.vertex((cx + sx, cy + sy, cz), (u, v))
                    a = first + 4 * (q - begin // 4)
                    # Cards are expanded to two triangles each, as Insomniac_Blender does (not stored indices).
                    builder.triangle(a, a + 1, a + 2, material, f"card{q}a")
                    builder.triangle(a + 3, a, a + 2, material, f"card{q}b")
                props["cards"] = f"LOD 0 corners {begin}-{end}: centre + (size x, size y, 0), two triangles per card"
        if builder.degenerate:
            props["degenerate"] = builder.degenerate_text()
        name = self.prototype_name("foliage", FOLIAGE, (offset - self.main.sections[FOLIAGE][0]) // 0xB0)
        if name:
            props["source_name"] = name
        return self.add_mesh(builder, props)

    def foliage(self, materials):
        """Foliage meshes and placements; returns the number of placements."""
        models = stride(self.main, FOLIAGE, 0xB0, "Foliage")
        rows = stride(self.main, FOLIAGE_PLACEMENTS, 0xE0, "Foliage placement")
        if rows is None:
            return 0
        known = {models[0] + 0xB0 * i for i in range(models[1])} if models else set()
        meshes = {}
        for i in range(rows[1]):
            at = rows[0] + 0xE0 * i
            (model,) = read(self.main.data, at + 0xC4)
            if model not in known:
                raise ValueError(f"Foliage placement {i} references unknown descriptor {model:x}")
            if model not in meshes:
                meshes[model] = self.foliage_mesh(model, materials)
            raw = read(self.main.data, at, "16f")
            obj = {"name": f"Foliage_0_{i:05d}", "parent": 0, "properties": {
                "rc_group": "Foliage", "source_index": i, "model_id": f"{model:x}", "source_offset": at,
                "source_matrix": neutral.floats(raw),
                "source_matrix_hex": neutral.hexbytes(self.main.data[at:at + 64])}}
            neutral.place(obj, neutral.affine(neutral.rows_from_row_vector(raw)))
            self.instance_name(obj, "foliage", i, rows[1])
            self.place(obj, meshes[model])
        return rows[1]

    def vegetation(self, materials):
        """Shrubs and Foliage with their placements, counted on the root."""
        self.materials = materials
        self.props["rc_count_shrub"] = self.optional("shrub", lambda: self.shrubs(materials), 0)
        self.props["rc_count_foliage"] = self.optional("foliage", lambda: self.foliage(materials), 0)

    # Gameplay Mobys.
    def gameplay(self, data):
        """Empties for the gameplay.dat Moby placements (the models are rc.actor's); returns how many."""
        from .ighw import Resource
        from .tod_names import class_id, name_of
        resource = Resource(data)
        rows = stride(resource, 0x7340, 0x48, "Gameplay Moby")
        if rows is None:
            return 0
        d = resource.data
        for i in range(rows[1]):
            at = rows[0] + 0x48 * i
            position = read(d, at + 0x18, "3f")
            ax, ay, az = read(d, at + 0x24, "3f")
            (scale,) = read(d, at + 0x30, "f")
            (moby,) = read(d, at + 0x3C, "H")
            props = {"rc_group": "Moby", "source_index": i, "moby_index": moby, "source_offset": at,
                     "source_record_hex": neutral.hexbytes(d[at:at + 0x48]),
                     "source_position": neutral.floats(position)}
            try:
                number = class_id(d, read(d, at)[0], f"gameplay Moby {i}")
            except ValueError as error:
                props["class_error"] = str(error)
                number = None
            if number is not None:
                props["class_id"] = number
                name = name_of(self.classes, number)
                if name:
                    props["class_name"] = name
            # Rotation Rz(z) Ry(y) Rx(x) (ZYX Euler, radians) times the uniform scale. ASSUMPTION (Insomniac_Blender):
            # gameplay positions are metres while main.dat is in yards, so the translation is divided by 0.9144 to
            # stay in the scene's source units; the stored floats are kept in source_position.
            cx, sx, cy, sy, cz, sz = math.cos(ax), math.sin(ax), math.cos(ay), math.sin(ay), math.cos(az), math.sin(az)
            rz = [[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]]
            ry = [[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]
            rx = [[1, 0, 0], [0, cx, -sx], [0, sx, cx]]
            r = [[sum(rz[a][k] * sum(ry[k][m] * rx[m][b] for m in range(3)) for k in range(3)) for b in range(3)]
                 for a in range(3)]
            matrix = [[r[a][b] * scale for b in range(3)] + [position[a] / self.level.units] for a in range(3)]
            obj = {"name": f"Moby_0_{i:05d}", "parent": 0, "properties": props}
            neutral.place(obj, matrix + [[0.0, 0.0, 0.0, 1.0]])
            self.instance_name(obj, "moby", i, rows[1])
            self.scene["objects"].append(obj)
        return rows[1]

    def finish(self, materials, gameplay):
        """Shrubs, Foliage, gameplay Mobys and names, after the shared Tie and terrain objects."""
        from .tod_environment import cubemaps, environment
        self.vegetation(materials)
        # TODO(schema): lights, fog, world. Kept raw on the root; cube faces written and listed.
        environment(self.main, self.props)
        self.props["rc_count_cubemap"] = self.optional(
            "cubemap", lambda: cubemaps(self.main, self.level.pixels, self.scene, self.folder, self.props), 0)
        if gameplay is None:
            self.props["rc_gameplay"] = "no gameplay.dat in the level cache"
        else:
            self.props["rc_count_moby"] = self.optional("gameplay", lambda: self.gameplay(gameplay), 0)
        self.name_materials()
        if self.names is not None:
            self.names.record(self.props)
            self.props["rc_debug_names"] = "the player's DEBUG.DAT (option debug_dat)"
        if self.classes is not None:
            self.props["rc_class_names"] = "the player's game-wide DEBUG.DAT (option game_debug_dat)"
