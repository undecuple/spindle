"""rc.level for the six later profiles (tods, qfb, acit, a4o, ffa, nexus): IGHW 1.1 resources in a level cache PSARC.

Adapted from rc-blender (commit 7854bda, ighw.py: Resource, embedded_cinematics, Level, part, export_level). Reads
level_cached.psarc and, when it sits beside it, the companion level_textures.psarc (tods, qfb) or
level_uncached.psarc (the other four) for the larger mips. Writes only into the texture folder.
"""
import hashlib
import math
from pathlib import Path

from . import neutral
from .binary import Archive, entry_id, read
from .textures import TextureFolder, compressed_dds, swizzled_rgba

OLD = ("tods", "qfb")


class Resource:
    def __init__(self, data):
        self.data = memoryview(data)
        if bytes(self.data[:4]) != b"IGHW" or read(self.data, 4)[0] != 65537:
            raise ValueError("Expected a big-endian IGHW 1.1 resource")
        self.sections = {}
        for i in range(read(self.data, 8)[0]):
            kind, offset, count, width = read(self.data, 32 + i * 16, "4I")
            count &= 0x0FFFFFFF
            if offset + count * width > len(self.data):
                raise ValueError(f"Section {kind:x} outside resource")
            self.sections[kind] = (offset, count, width)

    def section(self, kind):
        """(offset, count, width) of a section the caller needs; a missing one is a ValueError."""
        if kind not in self.sections:
            raise ValueError(f"missing IGHW section {kind:x}")
        return self.sections[kind]

    def rows(self, kind):
        start, count, width = self.sections.get(kind, (0, 0, 1))
        for i in range(count):
            yield start + i * width

    def ids(self, kind):
        return [read(self.data, i, "Q")[0] for i in self.rows(kind)]

    def references(self, kind):
        if kind not in self.sections:
            return
        start, _, length = self.sections[kind]
        if length % 16:
            raise ValueError("Invalid resource reference size")
        for i in range(start, start + length, 16):
            yield read(self.data, i, "QII")

    def resources(self, kind, buf):
        for uid, pos, size in self.references(kind):
            if pos + size > len(buf):
                raise ValueError("External IGHW pointer outside companion file")
            yield uid, Resource(memoryview(buf)[pos:pos + size])


def embedded_cinematics(main, pixels):
    for row in main.rows(0x17C00):
        ptr = read(main.data, row)[0]
        if not ptr & 0x80000000:
            raise ValueError("Unrecognized cinematic location")
        base = ptr & 0x7FFFFFFF
        size = read(pixels, base + 16)[0]
        if size < 32 or base + size > len(pixels):
            raise ValueError("Cinematic outside texture archive")
        yield base, Resource(memoryview(pixels)[base:base + size])


class Level:
    """The parts of one later-game level cache the readers use. Positions stay in source units (self.units = m/unit)."""

    def __init__(self, path, game, clips=False, models=False):
        path = Path(path)
        arc = Archive(path)

        def get(name):
            return arc.entry(entry_id(arc, name))

        def optional(name):
            """An entry's bytes, or None when the cache has no such entry."""
            if not any(p.lower().split("/")[-1] == name + ".dat" for p in arc.names):
                return None
            return get(name)

        self.optional = optional

        self.cinematics = []
        self.models = {}
        self.game = game
        self.old = game in OLD
        self.units = 0.9144 if self.old else 1.0
        self.shaders, self.textures, self.high, self.high_used = {}, {}, {}, set()
        self.companion = None
        filename = "level_textures.psarc" if self.old else "level_uncached.psarc"
        for name in (filename, filename.upper()):
            candidate = path.with_name(name)
            if candidate.is_file() and candidate != path:
                self.stream = Archive(candidate)
                self.stream_entry = entry_id(self.stream, "texstream" if self.old else "highmips")
                self.companion = candidate.name
                break
        self.pixels = get("textures")
        scene_bytes = get("main" if self.old else "zones")
        self.digest = hashlib.sha256(scene_bytes).hexdigest()
        if self.old:
            main = Resource(scene_bytes)
            if clips:
                self.cinematics = list(embedded_cinematics(main, self.pixels))
            if models:
                self.models = {i: (main, p) for i, p in enumerate(main.rows(0xD100))}
            self.zones = {0: main}
            self.vertices = Resource(get("vertices"))
            self.ties = {p: main for p in main.rows(0x3400)}
            for i, p in enumerate(main.rows(0x5000)):
                self.shaders[i] = (main, p)
            for p in main.rows(0x5200):
                offset, fmt, w, h = read(main.data, p, "I2xB17xHH")
                self.textures[p] = (offset, len(self.pixels) - offset, fmt & 15, w, h)
            if hasattr(self, "stream"):
                textures = list(main.rows(0x5200))
                entries = [read(main.data, p, "I2xH") for p in main.rows(0x9800)]
                for i, (start, index) in enumerate(entries):
                    end = entries[i + 1][0] if i + 1 < len(entries) else None
                    self.high[textures[index]] = (start, None if end is None else end - start)
        else:
            lookup = Resource(get("assetlookup"))
            if hasattr(self, "stream"):
                self.high = {uid & 0xFFFFFFFF: (start, size) for uid, start, size in lookup.references(0x1D1C0) if size}
            if clips and 0x1D800 in lookup.sections:
                self.cinematics = list(lookup.resources(0x1D800, get("cinematics")))
            if models and 0x1D600 in lookup.sections:
                self.models = {uid: (s, s.section(0xD100)[0]) for uid, s in lookup.resources(0x1D600, get("mobys"))
                               if 0xD100 in s.sections}
            self.zones = dict(lookup.resources(0x1DA00, scene_bytes))
            self.ties = dict(lookup.resources(0x1D300, get("ties"))) if 0x1D300 in lookup.sections else {}
            for uid, shader in lookup.resources(0x1D100, get("shaders")):
                self.shaders[uid] = (shader, shader.section(0x5000)[0])
            meta = lookup.section(0x1D140)[0]
            for i, (uid, offset, size) in enumerate(lookup.references(0x1D180)):
                fmt, _, x, y = read(lookup.data, meta + i * 4, "4B")
                if x > 16 or y > 16 or uid & 0xFFFFFFFF in self.textures:
                    raise ValueError("Invalid or ambiguous texture reference")
                self.textures[uid & 0xFFFFFFFF] = (offset, size, fmt, 1 << x, 1 << y)

    def image(self, texture):
        """("dds", bytes) for DXT formats 6-8, ("png", bytes) for swizzled 1, 3, 4, 5 and 11, or None."""
        off, size, fmt, w, h = self.textures[texture]
        # Code 1 (B8) is known from Tools of Destruction (Insomniac_Blender); the other profiles keep rc-blender's set.
        if fmt not in (1, 3, 4, 5, 6, 7, 8, 11) or (fmt == 1 and self.game != "tods"):
            return None

        # Later games often keep the largest mip in the companion archive.
        def byte_count():
            if fmt in (1, 3, 4, 5, 11):
                return w * h * (4 if fmt == 5 else 1 if fmt == 1 else 2)
            return ((w + 3) // 4) * ((h + 3) // 4) * (8 if fmt == 6 else 16)

        pixels = self.pixels
        if texture in self.high:
            begin, available = self.high[texture]
            if self.old:
                w, h = w * 2, h * 2
            required = byte_count()
            if available is None or available >= required:
                pixels = self.stream.entry(self.stream_entry, begin, required)
                self.high_used.add(texture)
                off, size = 0, required
            elif self.old:
                w, h = w // 2, h // 2
        while byte_count() > size and max(w, h) > 1:
            w, h = max(1, w // 2), max(1, h // 2)
        if byte_count() > size:
            return None
        if fmt in (1, 3, 4, 5, 11):
            from .textures import png
            return "png", png(w, h, swizzled_rgba(pixels, off, fmt, w, h))
        return "dds", compressed_dds(pixels, off, 128 + fmt, w, h)

    def placements(self):
        for zone_id, zone in self.zones.items():
            ids = zone.ids(0x7200)
            for i, p in enumerate(zone.rows(0x9240 if self.old else 0x7240)):
                ref = read(zone.data, p + 80)[0]
                uid = ref if self.old else ids[ref]
                yield zone_id, i, uid, read(zone.data, p, "16f"), p

    def terrain(self):
        for zone_id, zone in self.zones.items():
            ids = zone.ids(0x71A0)
            buf = self.vertices if self.old else zone
            for i, row in enumerate(zone.rows(0x6200)):
                index, v, ni, nv, mat = read(zone.data, row + 64, "IIHH4xH")
                pos = read(zone.data, row + (96 if self.old else 112), "3f")
                uid = mat if self.old else ids[mat]
                yield zone_id, i, tuple(x / 256 for x in pos), row, part(
                    buf, self.old, v, index * 2 if self.old else index, nv, ni, 24, (1 / 256,) * 3, uid)

    def tie(self, uid):
        asset = self.ties[uid]
        buf = self.vertices if self.old else asset
        row = uid if self.old else asset.section(0x3400)[0]
        table, number, base = read(asset.data, row, "I11xB4xI")
        scale = read(asset.data, row + 32, "3f")
        ids = asset.ids(0x5600)
        for i in range(number):
            p = table + i * 64
            index, first, nv, ni = read(asset.data, p, "IH2xH6xI")
            if not nv or not ni:
                continue
            if self.old:
                mat = read(asset.data, p + 40, "H")[0]
            else:
                mat = ids[read(asset.data, p + (33 if self.game == "acit" else 38), "B")[0]]
            yield part(buf, self.old, base + 20 * first, index * 2, nv, ni, 20, scale, mat)


def part(buf, old, v, index, nv, ni, stride, scale, shader):
    """One mesh piece: (positions, uvs, light, indices, shader, provenance). Positions in source units."""
    vbase, _, vsize = buf.section(0x9000 if old else (0x6000 if stride == 24 else 0x3000))
    ibase, _, isize = buf.section(0x9100 if old else (0x6100 if stride == 24 else 0x3200))
    if ni % 3 or index + ni * 2 > isize or v + stride * nv > vsize:
        raise ValueError(f"Bad mesh ranges {v}+{nv}*{stride}/{vsize}, {index}+{ni}*2/{isize}")
    indices = read(buf.data, ibase + index, f"{ni}H")
    if max(indices, default=0) >= nv:
        raise ValueError("Triangle outside vertex group")
    vertices, uvs, light = [], [], []
    for j in range(nv):
        x, y, z, lum, u, t = read(buf.data, vbase + v + j * stride, "4h2e")
        vertices.append((x * scale[0], y * scale[1], z * scale[2]))
        if not math.isfinite(u + t):
            raise ValueError("Non-finite UV")
        uvs.append((u, t))
        light.append(min(1, abs(lum) / 16384))
    where = f"v={v} stride={stride} nv={nv} index={index} ni={ni}"
    return vertices, uvs, light, indices, shader, where


def mesh_from_parts(name, parts, material):
    """(MeshBuilder, mesh properties) from parts. BakedLight goes to colours as grey, linear (TODO(schema): mesh
    attributes)."""
    mesh = neutral.MeshBuilder(name)
    sources = []
    for n, (verts, coords, brightness, indices, shader, where) in enumerate(parts):
        offset = len(mesh.positions)
        for xyz, uv, lum in zip(verts, coords, brightness):
            mesh.vertex(xyz, uv, color=(lum, lum, lum, 1.0))
        mat = material(shader)
        for j in range(0, len(indices), 3):
            a, b, c = indices[j:j + 3]
            mesh.triangle(offset + a, offset + b, offset + c, mat, f"p{n}@{j}")
        sources.append(f"p{n}: {where} shader={shader:x}")
    props = {"source": "; ".join(sources)}
    if mesh.degenerate:
        props["degenerate"] = mesh.degenerate_text()
    return mesh, props


def later_level(path, options):
    """Read one later-game level cache into a neutral scene. Y up, source units, units.scale = level.units."""
    from .materials import LaterMaterials

    game = options["game"]
    level = Level(path, game)
    folder = TextureFolder(options.get("texture_dir"), path, f"{game}_{Path(path).resolve().parent.name}")
    name = f"{game}_{Path(path).resolve().parent.name}"
    scene = neutral.new_scene(name, "Y", level.units)
    root = {"name": name, "properties": {
        "rc_reader": "rc.level", "rc_game": game, "placement_sha256": level.digest,
        "meters_per_unit": level.units, "source_axes": "Y up",
        "rc_uv_convention": "v flipped: schema v = 1 - source v",
        "rc_winding": "source order, not re-wound",
        "rc_vertex_colors": "BakedLight: min(1, |l| / 16384) as grey, linear; l is the 4th int16 of the vertex",
        "rc_companion": level.companion or "", "rc_texture_dir": str(folder.path)}}
    scene["objects"].append(root)
    materials = LaterMaterials(scene, root, folder, level)
    tod = None
    if game == "tods":
        # Tools of Destruction parts ported from Insomniac_Blender (tod_level.py).
        from .tod_level import TodLevel
        from .tod_names import load_class_names, load_debug_names
        tod = TodLevel(level, scene, root, folder, load_debug_names(options, path), load_class_names(options))
    ties = {}
    counts = {"Tie": 0, "Terrain": 0}

    def add_mesh(name, parts, extra=None):
        """Index of the new schema mesh, or None when every triangle is degenerate (recorded as no_faces).

        As in the HD reader, the placed objects of a mesh with no faces stay as empties with rc_no_faces.
        extra(mesh or None, props) adds reader-specific values before the properties are placed.
        """
        builder, props = mesh_from_parts(name, parts, materials.get)
        mesh = builder.build()
        if extra:
            extra(mesh, props)
        neutral.mesh_properties(root, name, mesh, props)
        if mesh is None:
            return None
        scene["meshes"].append(mesh)
        return len(scene["meshes"]) - 1

    def attach(obj, mesh_index):
        if mesh_index is None:
            obj["properties"]["rc_no_faces"] = True
        else:
            obj["mesh"] = mesh_index
        return obj

    for zone, index, uid, raw, row in level.placements():
        if uid not in ties:
            ties[uid] = add_mesh(f"Tie_{uid:x}", level.tie(uid),
                                 (lambda mesh, props, uid=uid: tod.tie_mesh(mesh, props, uid)) if tod else None)
        obj = attach({"name": f"Tie_{zone:x}_{index:05d}", "parent": 0, "properties": {
            "rc_group": "Tie", "zone_id": f"{zone:x}", "source_index": index, "model_id": f"{uid:x}",
            "source_offset": row, "source_matrix": neutral.floats(raw),
            "source_matrix_hex": neutral.hexbytes(read(level.zones[zone].data, row, "64s")[0])}}, ties[uid])
        neutral.place(obj, neutral.affine(neutral.rows_from_row_vector(raw)))
        if tod:
            tod.tie_object(obj, index, row)
        scene["objects"].append(obj)
        counts["Tie"] += 1
    for zone, index, pos, row, piece in level.terrain():
        name = f"Terrain_{zone:x}_{index}"
        obj = {"name": f"Terrain_{zone:x}_{index:05d}", "parent": 0, "translation": list(pos), "properties": {
            "rc_group": "Terrain", "zone_id": f"{zone:x}", "source_index": index, "source_offset": row}}
        mesh_index = add_mesh(name, [piece], (lambda mesh, props, obj=obj, index=index, row=row:
                                              tod.terrain(obj, mesh, props, index, row)) if tod else None)
        scene["objects"].append(attach(obj, mesh_index))
        counts["Terrain"] += 1
    if tod:
        tod.finish(materials, level.optional("gameplay"))
    if len(scene["objects"]) == 1:
        raise ValueError("Level has no supported geometry")
    root["properties"]["rc_count_tie"] = counts["Tie"]
    root["properties"]["rc_count_terrain"] = counts["Terrain"]
    return scene
