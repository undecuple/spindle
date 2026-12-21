# Ported from Insomniac_Blender (Insomniac Asset IO), https://github.com/Tzeentchnet/Insomniac_Blender,
# release 0.7.9 (commit 8e44152): insomniac_asset_io/games/ratchet_tod/debug_names.py (parse_debug_names) and
# insomniac_asset_io/games/class_names.py (the Tools of Destruction enum tables and read_class_id).
# Copyright (C) Insomniac Asset IO contributors.
# SPDX-License-Identifier: GPL-3.0-or-later
# Insomniac Asset IO is free software licensed under the GNU General Public License, version 3 or (at your option)
# any later version. The original files carry no per-file header; these lines restate the project's own licence
# statement (its LICENSE file and blender_manifest.toml).
#
# Changes for Spindle: standard library only; the files are only those the player names in the reader's options
# (no disc or ISO access, nothing copied beside the player's files); no name catalogue is bundled; a table whose
# count differs from the records decoded is not used and the mismatch is recorded. Malformed data raises ValueError.
"""Names from the player's own Tools of Destruction DEBUG.DAT files. See docs/formats-rc.md.

- The level's DEBUG.DAT (PS3_GAME/USRDIR/BUILT/LEVELS/<level>/DEBUG.DAT, loose beside the level archives) is a
  big-endian IGHW 1.1 file whose tables are index-parallel to main.dat and gameplay.dat: prototype records
  {u64 tuid, u32 name, u32 0}, instance records {u8 guid[16], u32 name, u16 zone, u16 0} and shader records (name at
  +0x08, four texture source paths at +0x20). The section ids and layouts follow ReLunacy's research, as
  Insomniac_Blender notes.
- The game-wide DEBUG.DAT (PS3_GAME/USRDIR/BUILT/GAME/DEBUG.DAT) holds enum lookup rows in 0x25600:
  {u32 string-offset array, u32 count, u32 count, u32 flags}; row 0 names the tables. kVTGenEnums is indexed by
  gameplay class number, kMaterialID by collision material byte.
- A gameplay record's first word points to a small IGHW 0.2 block whose 0x25200 payload starts with the class number.
"""
import uuid
from pathlib import Path

from .binary import read

PROTOTYPES = {"moby": 0x9480, "tie": 0x9280, "foliage": 0x9380, "shrub": 0x9580}
INSTANCES = {"moby": 0x73C0, "tie": 0x72C0, "foliage": 0x74C0, "shrub": 0x7560, "path": 0x7720, "volume": 0x7760,
             "clue": 0x77A0, "controller": 0x77D0, "pod": 0x7920, "area": 0x7960, "scent": 0x79A0}
SHADERS = 0x5D00
ENUM_ROWS = 0x25600
CLASS_SECTION = 0x25200
HEAD_FLAG = 0x01000000
MAX_RECORDS = 1_000_000
MAX_SIZE = 64 << 20
MAX_ENUM_ROWS = 256
MAX_ENUM_VALUES = 65_536


def cstring(data, pointer, limit, label):
    if not 0 < pointer < len(data):
        raise ValueError(f"{label}: name pointer {pointer:#x} is out of range")
    end = bytes(data[pointer:pointer + limit + 1]).find(b"\0")
    if end < 0:
        raise ValueError(f"{label}: name at {pointer:#x} is longer than {limit} bytes")
    text = bytes(data[pointer:pointer + end]).decode("latin1")
    if not text.isprintable():
        raise ValueError(f"{label}: name at {pointer:#x} is not printable")
    return text


def table(resource, kind, width, label):
    """(start, count) of a name table, or None when the file has no such section."""
    if kind not in resource.sections:
        return None
    start, count, actual = resource.sections[kind]
    if actual != width:
        raise ValueError(f"{label}: section {kind:x} stride is {actual:#x}; expected {width:#x}")
    if count > MAX_RECORDS:
        raise ValueError(f"{label}: section {kind:x} has {count} records")
    return start, count


def read_file(path, label):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"{label}: {path} is not a file")
    if path.stat().st_size > MAX_SIZE:
        raise ValueError(f"{label}: {path} is unreasonably large")
    return path.read_bytes()


class DebugNames:
    """Name tables of one level DEBUG.DAT. Each table is used only when its count equals the records decoded."""

    def __init__(self, data, label="DEBUG.DAT"):
        from .ighw import Resource
        r = Resource(data)
        d = r.data
        self.prototypes, self.instances, self.shaders, self.shader_paths = {}, {}, [], []
        self.mismatches = {}
        for kind, section in PROTOTYPES.items():
            rows = table(r, section, 0x10, label)
            if rows:
                self.prototypes[kind] = [cstring(d, read(d, rows[0] + 0x10 * i + 8)[0], 1024,
                                                 f"{label} {kind} prototype {i}") for i in range(rows[1])]
        for family, section in INSTANCES.items():
            rows = table(r, section, 0x18, label)
            if rows:
                found = []
                for i in range(rows[1]):
                    at = rows[0] + 0x18 * i
                    name = cstring(d, read(d, at + 0x10)[0], 1024, f"{label} {family} instance {i}")
                    # The 16 bytes print as a little-endian (Microsoft) GUID, as the game's instances.lua does.
                    found.append((name, str(uuid.UUID(bytes_le=bytes(d[at:at + 16]))), read(d, at + 0x14, "H")[0]))
                self.instances[family] = found
        rows = table(r, SHADERS, 0x30, label)
        if rows:
            for i in range(rows[1]):
                at = rows[0] + 0x30 * i
                self.shaders.append(cstring(d, read(d, at + 8)[0], 1024, f"{label} shader {i}"))
                pointers = read(d, at + 0x20, "4I")
                self.shader_paths.append([cstring(d, p, 1024, f"{label} shader {i} texture {k}") if p else ""
                                          for k, p in enumerate(pointers)])

    def checked(self, key, names, expected):
        """names when it covers every decoded record; otherwise None, with the mismatch recorded."""
        if names is None:
            return None
        if len(names) != expected:
            self.mismatches[key] = f"{len(names)} names for {expected} records"
            return None
        return names

    def prototype_names(self, kind, expected):
        return self.checked(f"{kind}_prototype", self.prototypes.get(kind), expected)

    def instance_names(self, family, expected):
        return self.checked(f"{family}_instance", self.instances.get(family), expected)

    def shader_names(self, expected):
        names = self.checked("shader", self.shaders or None, expected)
        return None if names is None else list(zip(names, self.shader_paths))

    def record(self, props):
        for key, text in sorted(self.mismatches.items()):
            props[f"debug_names.{key}.mismatch"] = text


def enum_table(data, name, allow_head=False, label="game DEBUG.DAT"):
    """One enum row of the game-wide DEBUG.DAT as a list (None for a null entry)."""
    from .ighw import Resource
    r = Resource(data)
    d = r.data
    rows = table(r, ENUM_ROWS, 0x10, label)
    if rows is None:
        raise ValueError(f"{label}: no enum lookup section {ENUM_ROWS:x}")
    start, count = rows
    if not 0 < count <= MAX_ENUM_ROWS:
        raise ValueError(f"{label}: unreasonable enum row count {count}")

    def row(index):
        strings, n = read(d, start + 0x10 * index, "2I")
        if n > MAX_ENUM_VALUES:
            raise ValueError(f"{label}: enum row {index} has an unreasonable count {n}")
        values = []
        for i, pointer in enumerate(read(d, strings, f"{n}I")):
            values.append(cstring(d, pointer, 256, f"{label} enum row {index} value {i}") if pointer else None)
        return values

    lookups = row(0)
    if not lookups or lookups[0] != "kEnumLookups":
        raise ValueError(f"{label}: enum row 0 is not kEnumLookups")
    if name not in lookups or lookups.index(name) >= count:
        raise ValueError(f"{label}: enum lookups have no {name} row")
    index = lookups.index(name)
    n, head, flags = read(d, start + 0x10 * index + 4, "3I")
    # Dense rows repeat the count with no flags; kMaterialID carries the head flag (a hand-written head of special
    # values, after which the generated list restarts).
    if not ((flags == 0 and head == n) or (allow_head and flags == HEAD_FLAG and 0 < head <= n)):
        raise ValueError(f"{label}: {name} row is not a dense table")
    return row(index)


def class_names(data):
    return enum_table(data, "kVTGenEnums")


def collision_material_names(data):
    return enum_table(data, "kMaterialID", allow_head=True)


def class_id(data, pointer, label):
    """The class number in a gameplay record's IGHW 0.2 class block, or None for a null pointer."""
    if not pointer:
        return None
    if bytes(data[pointer:pointer + 4]) != b"IGHW":
        raise ValueError(f"{label}: class block at {pointer:#x} has no IGHW magic")
    major, minor, sections = read(data, pointer + 4, "HHI")
    if (major, minor) != (0, 2):
        raise ValueError(f"{label}: class block at {pointer:#x} has IGHW version {major}.{minor}")
    if not 0 < sections <= 16:
        raise ValueError(f"{label}: class block at {pointer:#x} has {sections} sections")
    for i in range(sections):
        kind, offset = read(data, pointer + 0x10 + 0x10 * i, "2I")
        if kind == CLASS_SECTION:
            return read(data, pointer + offset)[0]
    raise ValueError(f"{label}: class block at {pointer:#x} has no {CLASS_SECTION:x} section")


def name_of(names, number):
    if names is None or number is None or not 0 <= number < len(names):
        return None
    return names[number]


def load_debug_names(options, source):
    """The level DEBUG.DAT named by option debug_dat, or None. Never searched for: the player names it."""
    if not options.get("debug_dat"):
        return None
    return DebugNames(read_file(options["debug_dat"], "debug_dat"), "debug_dat")


def load_class_names(options):
    """kVTGenEnums from the game-wide DEBUG.DAT named by option game_debug_dat, or None."""
    if not options.get("game_debug_dat"):
        return None
    return class_names(read_file(options["game_debug_dat"], "game_debug_dat"))
