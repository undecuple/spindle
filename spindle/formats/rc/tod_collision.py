# Ported from Insomniac_Blender (Insomniac Asset IO), https://github.com/Tzeentchnet/Insomniac_Blender,
# release 0.7.9 (commit 8e44152): insomniac_asset_io/games/ratchet_tod/level_collision.py
# (decode_level_collision_resource, _validate_record_values, _decode_triangle_prototype) and
# insomniac_asset_io/games/ratchet_tod/reader.py (read_level_collision's kMaterialID names).
# Copyright (C) Insomniac Asset IO contributors.
# SPDX-License-Identifier: GPL-3.0-or-later
# Insomniac Asset IO is free software licensed under the GNU General Public License, version 3 or (at your option)
# any later version. The original files carry no per-file header; these lines restate the project's own licence
# statement (its LICENSE file and blender_manifest.toml).
#
# Changes for Spindle: standard library only; the neutral scene instead of Blender objects; source units kept
# (yards; Insomniac_Blender converts to metres); no face is removed (Insomniac_Blender drops degenerate, zero-area and
# duplicate faces: here repeated-vertex faces are set aside in the mesh's properties and every other face is kept);
# per-face surface flags and material bytes become one material per (material byte, flags) pair, with the raw
# values in properties. Malformed data raises ValueError.
"""rc.collision: Tools of Destruction level collision (collision.dat). See docs/formats-rc.md.

A raw big-endian resource (not IGHW): a 0x80 header (record table +0x00, record count +0x04, prototype blob
+0x08 and length +0x0C, its end +0x30), 0x80-byte records (three padded basis rows, translation with w 1, bounding
sphere, AABB, flags << 24 | component index at +0x70, prototype offset +0x74, collision group +0x78, prototype
extent +0x7A, reserved +0x7C) and quantised triangle prototypes. A prototype holds its vertex count, base offset 0x60,
quantisation marker 1, face count, face offset and material-byte offset, a signed int32 base at +0x60 and groups of
eight u16 X, Y and Z deltas from +0x70, whose slots hold vertices 0, 4, 1, 5, 2, 6, 3, 7. A coordinate is
(base + delta) / 1024 yards. Face words: A = bits 18-26, B = bits 9-17, C = bits 0-8, surface flags = bits 27-31
(bit 0: no wall jump). One kMaterialID byte per face follows the faces. The face-word layout was first decoded by
@sowelilili (ReLunacy-ToD-tools); ReLunacy traced flag bit 0 and documented the material bytes and slot order, as
Insomniac_Blender notes.
"""
import hashlib
import math
from pathlib import Path

from . import neutral
from .binary import Archive, entry_id, read

SLOTS = (0, 2, 4, 6, 1, 3, 5, 7)       # vertex v is in slot SLOTS[v] of each eight-slot line
WORLD, TIE = 0x00, 0x20
MAX_RECORDS = 1_000_000
MAX_VERTICES = 512
NO_WALL_JUMP = 0x01


def prototype(data, at, extent, label):
    """(positions in yards, [(a, b, c, flags, material byte)] in source order) of one triangle prototype."""
    if at + max(extent, 0x70) > len(data):
        raise ValueError(f"{label}: prototype outside the resource")
    count, base_offset, marker, faces, face_at, reserved_a, material_at, reserved_b = read(data, at, "8H")
    if not 0 < count <= MAX_VERTICES or not faces:
        raise ValueError(f"{label}: unreasonable vertex or face count ({count}, {faces})")
    if base_offset != 0x60 or marker != 1:
        raise ValueError(f"{label}: unsupported base offset {base_offset:#x} or quantisation marker {marker}")
    if reserved_a or reserved_b or read(data, at + 0x6C)[0]:
        raise ValueError(f"{label}: non-zero reserved header data")
    groups = (count + 7) // 8
    if face_at != 0x70 + groups * 0x30 or material_at != (face_at + faces * 4 + 15) & ~15:
        raise ValueError(f"{label}: face or material data not where the vertex count puts it")
    if material_at + faces > extent:
        raise ValueError(f"{label}: faces overrun the prototype extent")
    base = read(data, at + 0x60, "3i")
    positions = []
    for g in range(groups):
        lines = [read(data, at + 0x70 + 0x30 * g + 16 * axis, "8H") for axis in range(3)]
        for v in range(min(8, count - 8 * g)):
            positions.append([(base[axis] + lines[axis][SLOTS[v]]) / 1024 for axis in range(3)])
    words = read(data, at + face_at, f"{faces}I")
    materials = read(data, at + material_at, f"{faces}B")
    triangles = []
    for word, material in zip(words, materials):
        a, b, c = (word >> 18) & 0x1FF, (word >> 9) & 0x1FF, word & 0x1FF
        if max(a, b, c) >= count:
            raise ValueError(f"{label}: face index exceeds {count} vertices")
        triangles.append((a, b, c, word >> 27, material))
    return positions, triangles


def records(data):
    """Yield (index, offset, rows, translation, flags, component, prototype offset, group, extent) per record."""
    table, count, blob, length = read(data, 0, "4I")
    (end,) = read(data, 0x30)
    if table != 0x80 or not 0 < count <= MAX_RECORDS:
        raise ValueError(f"Collision records at {table:#x} x {count}: expected 0x80 and a reasonable count")
    if blob != table + count * 0x80 or not length or end != blob + length or blob + length > len(data):
        raise ValueError("Collision prototype blob is not where the header puts it")
    for i in range(count):
        at = table + 0x80 * i
        values = read(data, at, "28f")
        rows = [values[0:4], values[4:8], values[8:12]]
        translation, sphere, low, high = values[12:16], values[16:20], values[20:23], values[24:27]
        if not all(math.isfinite(v) for v in (*values[0:16], *sphere, *low, *high)):
            raise ValueError(f"Collision record {i} contains non-finite values")
        if any(abs(r[3]) > 1e-6 for r in rows) or abs(translation[3] - 1.0) > 1e-6:
            raise ValueError(f"Collision record {i} has non-zero padding or translation w {translation[3]}")
        if sphere[3] < 0 or any(a > b for a, b in zip(low, high)):
            raise ValueError(f"Collision record {i} has a negative radius or an inverted box")
        packed, offset, group, extent, reserved = read(data, at + 0x70, "IIHHI")
        flags, component = packed >> 24, packed & 0xFFFFFF
        if reserved or flags not in (WORLD, TIE) or (flags == WORLD and component):
            raise ValueError(f"Collision record {i} has flags {flags:#x}, component {component} or reserved data")
        if offset % 16 or not extent or extent % 16 or offset + extent > length:
            raise ValueError(f"Collision record {i} has a bad prototype range {offset:#x} + {extent:#x}")
        yield i, at, rows, translation, flags, component, offset, group, extent, blob


def collision(path, options):
    """Read a level's collision.dat (in the PSARC given, or the file itself) into a neutral scene. Y up, yards."""
    from .tod_names import collision_material_names, read_file
    path = Path(path)
    if path.name.lower() == "collision.dat":
        data = path.read_bytes()
    else:
        archive = Archive(path)
        data = bytes(archive.entry(entry_id(archive, "collision")))
    names = (collision_material_names(read_file(options["game_debug_dat"], "game_debug_dat"))
             if options.get("game_debug_dat") else None)
    name = f"tods_{path.resolve().parent.name}_collision"
    scene = neutral.new_scene(name, "Y", 0.9144)
    root = {"name": name, "properties": {
        "rc_reader": "rc.collision", "rc_game": "tods", "source_sha256": hashlib.sha256(data).hexdigest(),
        "meters_per_unit": 0.9144, "source_axes": "Y up", "rc_winding": "source order, not re-wound",
        "rc_collision_faces": "every source face kept; repeated-vertex faces set aside in the mesh's degenerate"}}
    scene["objects"].append(root)
    meshes, kinds, materials = {}, {}, {}

    def material(byte, flags):
        if (byte, flags) not in materials:
            props = {"collision_material_id": byte, "surface_flags": flags, "no_wall_jump": bool(flags & NO_WALL_JUMP)}
            label = names[byte] if names and byte < len(names) and names[byte] else None
            if label:
                props["collision_material_name"] = label
            scene["materials"].append({"name": f"Collision_{byte}_{flags}", "base_color": [1.0, 1.0, 1.0, 1.0],
                                       "properties": props})
            materials[byte, flags] = len(scene["materials"]) - 1
        return materials[byte, flags]

    count = {WORLD: 0, TIE: 0}
    for i, at, rows, translation, flags, component, offset, group, extent, blob in records(data):
        if kinds.setdefault(offset, (flags, extent)) != (flags, extent):
            raise ValueError(f"Collision prototype {offset:#x} is shared with other flags or another extent")
        if offset not in meshes:
            positions, triangles = prototype(data, blob + offset, extent, f"collision prototype {offset:#x}")
            builder = neutral.MeshBuilder(f"Collision_{offset:08x}")
            for position in positions:
                builder.vertex(position)
            for n, (a, b, c, surface, byte) in enumerate(triangles):
                builder.triangle(a, b, c, material(byte, surface), f"f{n}")
            props = {"source": f"prototype={offset:#x} extent={extent:#x} vertices={len(positions)} "
                               f"faces={len(triangles)}",
                     "surface_flags": " ".join(str(t[3]) for t in triangles),
                     "material_ids": " ".join(str(t[4]) for t in triangles)}
            if builder.degenerate:
                props["degenerate"] = builder.degenerate_text()
            mesh = builder.build()
            neutral.mesh_properties(root, builder.name, mesh, props)
            if mesh is not None:
                scene["meshes"].append(mesh)
            meshes[offset] = None if mesh is None else len(scene["meshes"]) - 1
        family = "Tie" if flags == TIE else "Terrain"
        obj = {"name": f"Collision_{family}_{i:06d}", "parent": 0, "properties": {
            "rc_group": f"Collision_{family}", "source_index": i, "source_offset": at, "collision_flags": flags,
            "component_index": component, "collision_group": group, "prototype_offset": offset,
            "source_record_hex": neutral.hexbytes(data[at:at + 0x80])}}
        # The stored basis rows, transposed into the placement's columns; the translation in yards.
        matrix = [[rows[c][r] for c in range(3)] + [translation[r]] for r in range(3)] + [[0.0, 0.0, 0.0, 1.0]]
        neutral.place(obj, matrix)
        if meshes[offset] is None:
            obj["properties"]["rc_no_faces"] = True
        else:
            obj["mesh"] = meshes[offset]
        scene["objects"].append(obj)
        count[flags] += 1
    root["properties"]["rc_count_collision_terrain"] = count[WORLD]
    root["properties"]["rc_count_collision_tie"] = count[TIE]
    return scene
