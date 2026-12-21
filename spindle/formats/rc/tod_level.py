# Ported from Insomniac_Blender (Insomniac Asset IO), https://github.com/Tzeentchnet/Insomniac_Blender,
# release 0.7.9 (commit 8e44152): insomniac_asset_io/games/ratchet_tod/reader.py (read_tie's lightmap-UV stream,
# _tie_lightmap_uvs, _lightmap_infos, read_zones' Tie lightmap fields, _read_terrain's UFrag fields) and
# insomniac_asset_io/games/ratchet_tod/uv_animations.py (parse_uv_animations).
# Copyright (C) Insomniac Asset IO contributors.
# SPDX-License-Identifier: GPL-3.0-or-later
# Insomniac Asset IO is free software licensed under the GNU General Public License, version 3 or (at your option)
# any later version. The original files carry no per-file header; these lines restate the project's own licence
# statement (its LICENSE file and blender_manifest.toml).
#
# Changes for Spindle: standard library only; source units kept (yards; Insomniac_Blender converts to metres); values
# the schema has no field for are kept raw in properties; lightmap textures are written to the texture folder and
# listed, not composited (no Blender node graphs or drivers); a malformed record raises ValueError.
"""Tools of Destruction additions to rc.level (main.dat of level_cached.psarc). See docs/formats-rc.md.

- Baked lightmaps: the 0x5400 pool of 0x20-byte texture descriptors (light colour; 0x5410 holds the direction pool,
  not read). A Tie placement's u16 at +0x5A and a UFrag's u16 at +0x4E index the pool (0xFFFF: unlit). UFrag
  lightmap UVs are the vertex's half2 at +0x0C; a Tie mesh's are a half2 stream after the Tie's 0x14-stride vertex
  block, gated by the mesh's +0x0E byte and indexed by its +0x06 u16.
- Animated UVs: section 0x5C00, a 0x20-byte header of three counts (UFrag, Tie, Moby records) and 0x40-byte records.
"""
import math

from .binary import read
from .textures import compressed_dds, png, swizzled_rgba

NO_LIGHTMAP = 0xFFFF
LOCAL = 1
UV_ANIMATION = 0x5C00
UV_FRAMES_PER_SECOND = 60.0
KINDS = {1: "ufrag", 0: "tie", 2: "moby", 3: "moby"}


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

    def __init__(self, level, scene, root, folder):
        self.level, self.scene, self.root, self.folder = level, scene, root, folder
        self.props = root["properties"]
        self.main = level.zones[0]
        self.uv = uv_animations(self.main)
        self.lightmap_textures = {}
        self.pool = self.main.sections.get(0x5400)
        if self.pool and self.pool[2] != 0x20:
            raise ValueError(f"Lightmap record stride is {self.pool[2]:#x}; expected 0x20")

    # Lightmaps.
    def lightmap(self, index):
        """Name of the scene texture holding pool entry index (written once), or None when it cannot be decoded."""
        if index in self.lightmap_textures:
            return self.lightmap_textures[index]
        name = None
        if self.pool is None or index >= self.pool[1]:
            self.props[f"lightmap.{index}.missing"] = True
        else:
            p = self.pool[0] + index * 0x20
            offset, mips, word = read(self.main.data, p, "IHH")
            w, h = read(self.main.data, p + 0x18, "HH")
            gcm = (word >> 8) & ~0x40
            key = f"lightmap.{index}"
            self.props[f"{key}.entry"] = bytes(self.main.data[p:p + 0x20]).hex()
            self.props[f"{key}.format"] = gcm
            if word & 3 != LOCAL:
                self.props[f"{key}.not_local"] = True       # payload in main memory: not located
            else:
                image = descriptor_image(self.level.pixels, offset & 0x7FFFFFFF, gcm, w, h)
                if image is None:
                    self.props[f"{key}.unsupported_format"] = gcm
                else:
                    kind, payload = image
                    name = f"LM_{index:04d}"
                    path = self.folder.write(f"{name}.{kind}", payload)
                    self.scene["textures"].append({"name": name, "path": path, "colorspace": "sRGB"})
        self.lightmap_textures[index] = name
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

    def tie_object(self, obj, row):
        lightmap, = read(self.main.data, row + 0x5A, "H")
        scale, = read(self.main.data, row + 0x60, "f")
        self.place_lightmap(obj, lightmap, scale)

    # UFrags (terrain).
    def terrain(self, obj, mesh, props, index, row):
        """UFrag id, lightmap index and UVs (second layer, vertex +0x0C) and UV animation of one terrain row."""
        obj["properties"]["ufrag_id"] = f"{read(self.main.data, row, 'Q')[0]:016x}"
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
