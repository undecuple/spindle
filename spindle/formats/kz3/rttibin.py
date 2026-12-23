"""Decoder for Killzone 3 `.core` files (RTTIBin<1.73>), driven by the engine's RTTI schema.

Adapted from the Killzone 3 port's tools/core.py (which decodes 95 % of the disc's cores with the same rules), made
strict: decode() raises FormatError unless every object decodes, every stored object length matches and no byte is
left over. No Blender, no game data: the class list comes from an RTTI schema file that the player's own build
dumps from their own executable (see docs/formats-kz3.md).

Layout (big-endian):

  0x00  "RTTIBin<1.73>" (13 bytes), 3 bytes, then 16 header bytes
  0x20  type table: size-coded count, count x (u8 length, name)
        object list: size-coded n, n x type index (u8, or u16 with more than 256 types), size-coded m,
        n x (16-byte id, u32 stored length; both 0 for some objects), size-coded count + that many unit tokens
        string groups: count, each: type index (String / Filename / WString), count, count x (size, length, data)
        allocation table: m, n, n x token. token = size, alignment, 81 00 ff ff, owner (0xff alone = none)
  then per object: list A (count, tokens: arrays the object owns), list B (count, tokens: binary payload sizes),
        the reflected fields, and for MsgReadBinary classes an opaque payload up to the stored length.

  Fields: the members of the serialised class chain, bases first. Primitives are raw big-endian, enums 1/2/4 bytes,
  strings an index into their group (u8, or u16 when the group has more than 256 entries), T[] a size-coded count
  and the elements, T* a flag byte (0: object index + 1 as u8 or u16, 0 = null; 2: size-coded length + 32 hex
  digits naming an object of another file).
"""
import json
import struct

from ...core.schema import SchemaError


class FormatError(SchemaError):
    """The input is not what the reader expects. A SchemaError, so the CLI reports it as bad input (exit code 2)."""


class Reader:
    def __init__(self, data, pos=0):
        self.d, self.p = data, pos

    def u8(self):
        if self.p >= len(self.d):
            raise FormatError(f"read past the end at {self.p:#x}")
        v = self.d[self.p]
        self.p += 1
        return v

    def raw(self, n):
        if n < 0 or self.p + n > len(self.d):
            raise FormatError(f"read of {n} bytes past the end at {self.p:#x}")
        v = self.d[self.p:self.p + n]
        self.p += n
        return v

    def size(self):
        b = self.u8()
        if b < 0x80:
            return b
        if b == 0x80:
            return int.from_bytes(self.raw(4), "big")
        return int.from_bytes(self.raw((b & 0x7F) + 1), "big")  # 0x81 = u16

    def strlen(self):
        b = self.u8()
        if b == 0xFE:
            return int.from_bytes(self.raw(2), "big")
        if b == 0xFF:
            return int.from_bytes(self.raw(4), "big")
        return b

    def unpack(self, fmt):
        return struct.unpack(fmt, self.raw(struct.calcsize(fmt)))[0]


class Schema:
    """The RTTI schema: {"classes": [{"name", "bases", "base_words", "members": [{"name", "type", "flags"}],
    "size"}], "types": {name: {"kind", "size", "values"}}}."""

    def __init__(self, source):
        if isinstance(source, dict):
            data = source
        else:
            try:
                with open(source, encoding="utf-8") as stream:
                    data = json.load(stream)
            except (OSError, ValueError) as error:
                raise FormatError(f"RTTI schema {source}: {error}") from None
        if not isinstance(data, dict) or not isinstance(data.get("classes"), list):
            raise FormatError("RTTI schema: expected an object with a 'classes' list")
        for i, c in enumerate(data["classes"]):
            if not isinstance(c, dict) or not isinstance(c.get("name"), str):
                raise FormatError(f"RTTI schema: classes[{i}]: expected an object with a name")
        self.classes = {c["name"]: c for c in data["classes"]}
        self.types = data.get("types", {})
        if not isinstance(self.types, dict):
            raise FormatError("RTTI schema: expected 'types' to be an object")
        self._checked, self._chain, self._fields = set(), {}, {}

    def cls(self, name):
        """A class of the schema, its shape checked on first use: a schema has about 2,000 classes, a level uses few."""
        c = self.classes[name]
        if name not in self._checked:
            bases, words, members = c.get("bases"), c.get("base_words", []), c.get("members")
            if not (isinstance(bases, list) and all(isinstance(b, str) for b in bases)
                    and isinstance(words, list) and all(isinstance(w, list) and len(w) == 2 and isinstance(w[0], str)
                                                        and isinstance(w[1], int) for w in words)
                    and isinstance(members, list) and all(isinstance(m, dict) and isinstance(m.get("name"), str)
                                                          and isinstance(m.get("type"), str)
                                                          and isinstance(m.get("flags"), int) for m in members)
                    and isinstance(c.get("size"), (int, type(None)))):
                raise FormatError(f"RTTI schema: class {name!r}: its bases, base_words, members or size are not what "
                                  "the schema format says")
            self._checked.add(name)
        return c

    def type(self, name):
        """A type of the schema that is not a class, its shape checked, or None."""
        info = self.types.get(name)
        if not info:
            return None
        if (not isinstance(info, dict) or not isinstance(info.get("size"), (int, type(None)))
                or not isinstance(info.get("values"), (dict, type(None)))):
            raise FormatError(f"RTTI schema: type {name!r}: expected an object with a size and values")
        return info

    def chain(self, name):
        """Every class in the base graph, bases first (cycles in a few base graphs are cut)."""
        if name not in self._chain:
            seen, visiting = [], set()

            def walk(n):
                visiting.add(n)
                for b in self.cls(n)["bases"]:
                    if b in self.classes and b not in seen and b not in visiting:
                        walk(b)
                if n not in seen:
                    seen.append(n)
            if name not in self.classes:
                raise FormatError(f"class {name!r} is not in the RTTI schema")
            walk(name)
            self._chain[name] = seen
        return self._chain[name]

    def primary(self, name, seen=None):
        """The serialised class chain: the first base always, a further base only when its base-list word is a
        small non-zero subobject offset."""
        seen = seen if seen is not None else []
        if name not in self.classes or name in seen:
            return seen
        c = self.cls(name)
        words = {b: w for b, w in c.get("base_words", [])}
        for i, b in enumerate(c["bases"]):
            if b in self.classes and (i == 0 or 0 < words.get(b, 0) < 0x1000):
                self.primary(b, seen)
        if name not in seen:
            seen.append(name)
        return seen

    def fields(self, name):
        if name not in self._fields:
            if name not in self.classes:
                raise FormatError(f"class {name!r} is not in the RTTI schema")
            self._fields[name] = [(k, m) for k in self.primary(name) for m in self.cls(k)["members"]]
        return self._fields[name]


PRIMS = {
    "float": ">f", "double": ">d", "int": ">i", "int32": ">i", "uint": ">I", "uint32": ">I",
    "int16": ">h", "uint16": ">H", "int8": ">b", "uint8": ">B", "bool": ">B", "uint64": ">Q",
    "wchar": ">H", "HalfFloat": ">H", "MaterialType": ">H", "RenderDataPriority": ">H",
}
STRINGS = ("String", "Filename", "WString")
CUSTOM_TAIL = {"SimpleSoundResource": 12}
SKIP_FLAGS = 0x2
TYPE_ALIAS = {"RegularSkinnedMeshResource": "RegularSkinnedMeshResourceNG"}
OPAQUE_TAIL = ("SoundBankResource", "PhysicsCollisionResource", "GameScript", "MusicResource",
               "ControlledSoundResource", "AIWaypointGrid")
TOKEN = bytes.fromhex("8100ffff")
MAGIC = b"RTTIBin<1.73>"


class Object:
    """One decoded object: cls, index, values {member: value}, and for binary classes blob (bytes), inline (the
    list-B payload sizes) and end (the file offset where the object ends)."""
    __slots__ = ("index", "cls", "values", "blob", "inline", "end", "file")

    def __init__(self, index, cls):
        self.index, self.cls, self.values = index, cls, {}
        self.blob, self.inline, self.end, self.file = None, 0, 0, None

    def __getitem__(self, key):
        return self.values[key]

    def get(self, key, default=None):
        return self.values.get(key, default)


class Core:
    def __init__(self, data, schema):
        self.s, self.r = schema, Reader(data)
        r = self.r
        if bytes(r.raw(13)) != MAGIC:
            raise FormatError("not an RTTIBin<1.73> file")
        r.raw(3)
        r.raw(16)
        r.p = 0x20
        self.types = [bytes(r.raw(r.u8())).decode("ascii", "replace") for _ in range(r.size())]
        n = r.size()
        self._tw = (lambda: r.unpack(">H")) if len(self.types) > 256 else r.u8
        self.roots = [self._tw() for _ in range(n)]
        for t in self.roots:
            if t >= len(self.types):
                raise FormatError(f"type index {t} outside the type table")
        r.size()
        self.ids = [(bytes(r.raw(16)), r.unpack(">I")) for _ in range(n)]
        for _ in range(r.size()):
            self.token()
        self.groups = {}
        for _ in range(r.size()):
            ti, count = self._tw(), r.size()
            if ti >= len(self.types):
                raise FormatError(f"string group type index {ti} outside the type table")
            name = self.types[ti]
            items = []
            for _ in range(count):
                size = r.size()
                start = r.p
                r.strlen()
                raw = bytes(r.raw(size - (r.p - start)))
                items.append(raw.decode("utf-16-be", "replace") if name == "WString" else raw.decode("latin-1"))
            self.groups[name] = items
        r.size()
        if r.size() != n:
            raise FormatError("the allocation table and the object list differ in length")
        self.objtab = [self.token() for _ in range(n)]
        self.objects = []

    def token(self):
        size = self.r.size()
        self.r.size()
        if bytes(self.r.raw(4)) != TOKEN:
            raise FormatError(f"unexpected allocation token at {self.r.p - 4:#x}")
        if self.r.p < len(self.r.d) and self.r.d[self.r.p] == 0xFF:
            self.r.p += 1
            return size, None
        return size, self.r.size()

    def decode(self):
        """Decode every object, check every stored length and that no byte is left. Returns the objects."""
        r = self.r
        for i, type_index in enumerate(self.roots):
            cname = TYPE_ALIAS.get(self.types[type_index], self.types[type_index])
            if cname not in self.s.classes:
                raise FormatError(f"object {i}: class {cname!r} is not in the RTTI schema")
            allocs = [self.token() for _ in range(r.size())]
            allocs_b = [self.token() for _ in range(r.size())]
            obj = Object(i, cname)
            obj.inline = sum(t[0] for t in allocs_b)
            start = r.p
            self.cur_allocs, self.alloc_i = allocs, 0
            chain = self.s.chain(cname)
            opaque = cname not in CUSTOM_TAIL and (cname in OPAQUE_TAIL or "MsgReadBinary" in chain
                                                   or "PhysicsResource" in chain)
            try:
                self.decode_fields(cname, obj.values)
                if cname in CUSTOM_TAIL:
                    obj.values["_tail"] = [r.unpack(">I") for _ in range(CUSTOM_TAIL[cname] // 4)]
                if opaque:
                    want = self.ids[i][1]
                    if want == 0:
                        nxt = self.find_header(r.p, i + 1)
                        if nxt is None:
                            nxt = self.lookahead_end(r.p, i)
                        if nxt is None:
                            raise FormatError("binary payload with no stored length and no next object found")
                        want = nxt - start
                    if want < r.p - start:
                        raise FormatError(f"stored length {want} is shorter than the fields")
                    obj.blob = bytes(r.raw(want - (r.p - start)))
            except FormatError as error:
                raise FormatError(f"object {i} ({cname}) at {start:#x}: {error}") from None
            if self.ids[i][1]:
                if r.p - start != self.ids[i][1]:
                    raise FormatError(f"object {i} ({cname}): decoded {r.p - start} bytes, stored length "
                                      f"{self.ids[i][1]}")
            elif not self.next_header_ok(r.p, i + 1):
                raise FormatError(f"object {i} ({cname}): the next object does not start where it ends")
            obj.end = r.p
            self.objects.append(obj)
        if r.p != len(r.d):
            raise FormatError(f"{len(r.d) - r.p} bytes left after the last object")
        return self.objects

    def next_header_ok(self, p, nxt):
        if nxt >= len(self.roots):
            return p == len(self.r.d)
        save = self.r.p
        try:
            self.r.p = p
            toks = [self.token() for _ in range(self.r.size())]
            return all(t[1] == nxt for t in toks)
        except FormatError:
            return False
        finally:
            self.r.p = save

    def find_header(self, p, nxt, limit=4096):
        if nxt >= len(self.roots):
            return len(self.r.d)
        d, save, end = self.r.d, self.r.p, min(p + limit, len(self.r.d))
        try:
            t = d.find(TOKEN, p, end)
            while t != -1:
                for q in range(max(p, t - 12), t):
                    self.r.p = q
                    try:
                        k = self.r.size()
                        if not 0 < k <= 4096:
                            continue
                        toks = [self.token() for _ in range(k)]
                    except FormatError:
                        continue
                    if all(x[1] == nxt for x in toks):
                        return q
                t = d.find(TOKEN, t + 1, end)
            return None
        finally:
            self.r.p = save

    def lookahead_end(self, p, i, limit=8_000_000):
        gap = 0
        for j in range(i + 1, min(len(self.roots), i + 64)):
            h = self.find_header(p, j, limit)
            if h is not None:
                return h - gap
            if not self.ids[j][1]:
                return None
            gap += self.ids[j][1] + 2
        return None

    def decode_fields(self, cname, out):
        for _, m in self.s.fields(cname):
            if m["flags"] & SKIP_FLAGS:
                t = m["type"]
                if m["flags"] == 0x2 and t.endswith("[]") and not t[:-2].endswith(("*", "^")):
                    et = t[:-2]
                    if et == "uint8":
                        n = self.r.unpack(">I")
                        if n and self.alloc_i < len(self.cur_allocs):
                            self.alloc_i += 1
                        out[m["name"]] = bytes(self.r.raw(n))
                        continue
                    esz = struct.calcsize(PRIMS[et]) if et in PRIMS else self.s.cls(et).get("size") if et in self.s.classes else 0
                    if (et != "LightProbe" and self.alloc_i < len(self.cur_allocs) and esz
                            and self.cur_allocs[self.alloc_i][0] % esz == 0):
                        n = self.cur_allocs[self.alloc_i][0]
                        self.alloc_i += 1
                        out[m["name"]] = bytes(self.r.raw(n))
                    else:
                        out[m["name"]] = b""
                elif m["flags"] == 0x2 and t in self.s.classes and not t.endswith(("]", "*", "^")):
                    sub = {}
                    self.decode_fields(t, sub)
                    out[m["name"]] = sub
                continue
            out[m["name"]] = self.value(m["type"])

    def index(self, count, limit=255):
        return self.r.unpack(">H") if count > limit else self.r.u8()

    def value(self, t):
        r = self.r
        if t.endswith("[]") or t.endswith("[tiny]"):
            et = t[:t.rindex("[")]
            n = r.size()
            if n > len(r.d) - r.p:
                raise FormatError(f"array count {n} is larger than the rest of the file")
            if n:
                self.alloc_i += 1
            return [self.value(et) for _ in range(n)]
        if t.endswith("*") or t.endswith("^"):
            flag = r.u8()
            if flag == 2:
                return {"ref": "external", "hash": bytes(r.raw(r.size())).decode("ascii", "replace")}
            if flag != 0:
                raise FormatError(f"unknown reference flag {flag}")
            idx = self.index(len(self.roots))
            if idx > len(self.roots):
                raise FormatError(f"object reference {idx - 1} outside the object list")
            return {"ref": None if idx == 0 else idx - 1}
        if t in STRINGS:
            items = self.groups.get(t)
            idx = self.index(len(items or ()), 256)
            if items is None or idx >= len(items):
                raise FormatError(f"{t} index {idx} outside its string group")
            return items[idx]
        if t in PRIMS:
            return r.unpack(PRIMS[t])
        info = self.s.type(t)
        if info and str(info.get("kind", "")).startswith("0x0404"):
            width = {1: ">B", 2: ">H", 4: ">I"}.get(info.get("size"))
            if width is None:
                raise FormatError(f"enum {t!r} has an unexpected size")
            v = r.unpack(width)
            return f"{(info.get('values') or {}).get(str(v), '?')} ({v})"
        if info and str(info.get("kind", "")).startswith("0x01"):
            if info.get("size") is None or info["size"] < 0:
                raise FormatError(f"type {t!r} has no size in the RTTI schema")
            return bytes(r.raw(info["size"])).hex()
        if t == "Pose":
            res = {}
            self.decode_fields(t, res)
            flag = r.u8()
            res["flag"] = flag
            if flag:
                n = r.unpack(">I")
                res["bones"] = n
                res["local"] = bytes(r.raw(n * 48))
                res["matrices"] = bytes(r.raw(n * 64))
                m = r.unpack(">I")
                res["extra"] = bytes(r.raw(m * 4))
            return res
        if t in self.s.classes:
            sub = {}
            self.decode_fields(t, sub)
            return sub
        raise FormatError(f"unknown type {t!r}")


def enum_number(value):
    """The number of a decoded enum value ("Name (n)"), or None."""
    if isinstance(value, str) and value.endswith(")") and "(" in value:
        try:
            return int(value[value.rindex("(") + 1:-1])
        except ValueError:
            return None
    return None


def enum_name(value):
    return value[:value.rindex(" (")] if isinstance(value, str) and " (" in value else value


def reference_key(object_id):
    """The form in which external references name an object: its 16-byte id with each 4-byte group reversed."""
    return b"".join(object_id[i:i + 4][::-1] for i in range(0, 16, 4)).hex()


def decode(data, schema):
    core = Core(data, schema)
    try:
        core.decode()
    except RecursionError:
        raise FormatError("the RTTI schema's classes nest too deep; one may hold itself") from None
    return core
