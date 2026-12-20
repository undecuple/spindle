"""Synthetic Killzone 3 level files for the kz3 reader's tests: a tiny RTTI schema, an RTTIBin<1.73> writer and a
level that uses every path the reader takes. No game data: every byte is made here.

    python3 tests/kz3_fixture.py OUT_FOLDER     writes level.core, level.corestream, shared.core, rtti.json and
                                                level.psarc (the same three files in an archive)
"""
import json
import os
import struct
import sys
import zlib

MAGIC = b"RTTIBin<1.73>"
TOKEN = bytes.fromhex("8100ffff")


def _enum(names):
    return {"kind": "0x04040003", "size": 4, "values": {str(k): v for k, v in names.items()}}


def _cls(name, bases=(), members=(), words=None):
    return {"name": name, "bases": list(bases), "base_words": [[b, 0] for b in bases] if words is None else words,
            "members": [{"name": n, "type": t, "flags": f} for n, t, f in members], "size": 0}


def schema():
    """A small RTTI schema with the classes and members the reader uses (the real one comes from the player's
    executable and has about 2,000 classes)."""
    vec3 = [("X", "float", 0), ("Y", "float", 0), ("Z", "float", 0)]
    classes = [
        _cls("RTTIObject"), _cls("RTTIRefObject", ["RTTIObject"]), _cls("CoreObject", ["RTTIRefObject"]),
        _cls("BaseResource", ["CoreObject"]), _cls("MsgReadBinary"),
        _cls("Resource", ["BaseResource"], [("Name", "String", 0), ("NameIsIdentifier", "bool", 0)]),
        _cls("FVector3", members=vec3), _cls("FVector4", members=vec3 + [("W", "float", 0)]),
        _cls("ProjMatrix", members=[(f"Col{i}", "FVector4", 0) for i in range(4)]),
        _cls("BoundingBox3", members=[("Min", "FVector3", 0), ("Max", "FVector3", 0)]),
        _cls("VertexArrayResource", ["BaseResource", "MsgReadBinary"]),
        _cls("IndexArrayResource", ["BaseResource", "MsgReadBinary"]),
        _cls("Texture", ["Resource", "MsgReadBinary"]),
        _cls("MeshResourceBase", ["Resource"], [("BoundingBox", "BoundingBox3", 1), ("IsSkinned", "bool", 1)]),
        _cls("StaticMeshResource", ["MeshResourceBase"], [("Primitives", "RenderingPrimitiveResource*[]", 0x101),
                                                          ("LocalTranslateScale", "FVector4", 1)]),
        _cls("LodMeshResourcePart", members=[("Mesh", "MeshResourceBase*", 0x100), ("Distance", "float", 0)]),
        _cls("LodMeshResource", ["MeshResourceBase"], [("Meshes", "LodMeshResourcePart[]", 0),
                                                       ("MaxDistance", "float", 0)]),
        _cls("MultiMeshResourcePart", members=[("Mesh", "MeshResourceBase*", 0x100), ("Transform", "ProjMatrix", 0)]),
        _cls("MultiMeshResource", ["MeshResourceBase"], [("Parts", "MultiMeshResourcePart[]", 0)]),
        _cls("PrimitiveResource", ["BaseResource"], [
            ("VertexArray", "VertexArrayResource*", 0x100), ("IndexArray", "IndexArrayResource*", 0),
            ("IndexOffset", "int", 0), ("BoundingBox", "BoundingBox3", 0), ("StartIndex", "int", 0),
            ("EndIndex", "int", 0)]),
        _cls("RenderingPrimitiveResource", ["PrimitiveResource"], [("RenderEffects", "RenderEffectResource*", 0)]),
        _cls("RenderPass", members=[
            ("UseStencil", "bool", 0), ("CullMode", "ECull", 0), ("BlendMode", "ELayerOperation", 0),
            ("WriteDepth", "bool", 0), ("DepthTestFunc", "EAlphaDepth", 0), ("AlphaTestFunc", "EAlphaDepth", 0),
            ("AlphaTestValue", "uint8", 0), ("ColorMask", "uint16", 0)]),
        _cls("TextureBinding", members=[("Sampler", "String", 0), ("Texture", "Texture*", 0x100),
                                        ("MipMapBias", "HalfFloat", 0), ("PackedData", "uint16", 1)]),
        _cls("RenderTechnique", members=[("RenderPass", "RenderPass", 0), ("TechniqueType", "ERenderTechniqueType", 0),
                                         ("TextureBindings", "TextureBinding[]", 0)]),
        _cls("RenderEffectResource", ["Resource"], [("RenderTechniques", "RenderTechnique[]", 0)]),
        _cls("WorldNode", ["CoreObject"], [("Orientation", "ProjMatrix", 0)]),
        _cls("StaticMeshInstance", ["WorldNode"], [("Name", "String", 0), ("Resource", "MeshResourceBase*", 0x100)]),
    ]
    types = {
        "ECull": _enum({0: "Off", 1: "CW", 2: "CCW"}),
        "ELayerOperation": _enum({0: "Write", 3: "Add", 5: "AlphaBlend"}),
        "EAlphaDepth": _enum({1: "Less", 3: "LessOrEqual", 4: "Greater", 6: "GreaterOrEqual", 7: "Disable"}),
        "ERenderTechniqueType": _enum({17: "Deferred.Pass1_end", 18: "Deferred.Transparency"}),
    }
    return {"classes": classes, "types": types}


# encoding helpers
def size(v):
    if v < 0x80:
        return bytes([v])
    if v < 0x10000:
        return b"\x81" + struct.pack(">H", v)
    return b"\x80" + struct.pack(">I", v)


def token(n, owner=None):
    return size(n) + size(16) + TOKEN + (b"\xff" if owner is None else size(owner))


def ref(i):
    return {"ref": i}


def ext(key):
    return {"ref": "external", "hash": key}


def vec3(x, y, z):
    return {"X": x, "Y": y, "Z": z}


def vec4(x, y, z, w):
    return {"X": x, "Y": y, "Z": z, "W": w}


def matrix(cols):
    return {f"Col{i}": vec4(*c) for i, c in enumerate(cols)}


def translate(x, y, z):
    return matrix([(1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (x, y, z, 1)])


def box(lo, hi):
    return {"Min": vec3(*lo), "Max": vec3(*hi)}


class Writer:
    """Writes an RTTIBin<1.73> core. Objects are (class, values, payload, inline sizes, object id); a payload may
    be a function of the file offset where it starts (index arrays pad to a 4-byte offset)."""

    def __init__(self, rtti):
        self.rtti = rtti
        self.classes = {c["name"]: c for c in rtti["classes"]}
        self.objects = []

    def add(self, cls, values, payload=None, inline=(), object_id=None):
        self.objects.append((cls, values, payload, list(inline), object_id or bytes(16)))
        return len(self.objects) - 1

    def fields(self, name):
        out = []
        c = self.classes[name]
        for i, b in enumerate(c["bases"]):
            if i == 0 and b in self.classes:
                out += self.fields(b)
        return out + c["members"]

    def strings_of(self, t, v, out):
        if t.endswith("[]"):
            for x in v:
                self.strings_of(t[:-2], x, out)
        elif t == "String":
            if v not in out:
                out.append(v)
        elif t in self.classes and not t.endswith("*"):
            for m in self.fields(t):
                self.strings_of(m["type"], v[m["name"]], out)

    def value(self, t, v):
        if t.endswith("[]"):
            return size(len(v)) + b"".join(self.value(t[:-2], x) for x in v)
        if t.endswith("*"):
            if v is None or v.get("ref") is None:
                return b"\x00" + self._index(0, len(self.objects), 255)
            if v["ref"] == "external":
                return b"\x02" + size(len(v["hash"])) + v["hash"].encode("ascii")
            return b"\x00" + self._index(v["ref"] + 1, len(self.objects), 255)
        if t == "String":
            return self._index(self.strings.index(v), len(self.strings), 256)
        prims = {"float": ">f", "int": ">i", "uint8": ">B", "uint16": ">H", "bool": ">B", "HalfFloat": ">H"}
        if t in prims:
            return struct.pack(prims[t], v)
        if t in self.rtti["types"]:
            return struct.pack(">I", v)
        return b"".join(self.value(m["type"], v[m["name"]]) for m in self.fields(t))

    @staticmethod
    def _index(i, count, limit):
        return struct.pack(">H", i) if count > limit else bytes([i])

    def encode(self):
        types = []
        for cls, *_ in self.objects:
            if cls not in types:
                types.append(cls)
        self.strings = []
        for cls, values, *_ in self.objects:
            self.strings_of(cls, values, self.strings)
        if self.strings:
            types.append("String")
        head = MAGIC + b"  \x01" + bytes(16)
        tables = size(len(types)) + b"".join(bytes([len(t)]) + t.encode() for t in types)
        tables += size(len(self.objects)) + bytes(types.index(o[0]) for o in self.objects)
        bodies = []
        for cls, values, payload, inline, object_id in self.objects:
            bodies.append((b"".join(self.value(m["type"], values[m["name"]]) for m in self.fields(cls)),
                           payload, inline))
        strings = b""
        if self.strings:
            strings = size(1) + bytes([types.index("String")]) + size(len(self.strings))
            for s in self.strings:
                data = s.encode("latin-1")
                strings += size(1 + len(data)) + bytes([len(data)]) + data
        else:
            strings = size(0)
        # Object lengths depend on payloads that depend on their file offset: lay the file out twice.
        lengths = [0] * len(self.objects)
        for _ in range(2):
            ids = size(len(self.objects)) + b"".join(o[4] + struct.pack(">I", n) for o, n in zip(self.objects, lengths))
            alloc = size(len(self.objects)) + size(len(self.objects)) + b"".join(token(64) for _ in self.objects)
            out = bytearray(head + tables + ids + size(0) + strings + alloc)
            for i, (fields, payload, inline) in enumerate(bodies):
                out += size(0) + size(len(inline)) + b"".join(token(n, i) for n in inline)
                start = len(out)
                out += fields
                if payload is not None:
                    out += payload(len(out)) if callable(payload) else payload
                lengths[i] = len(out) - start
        return bytes(out)


# payloads
def s16n(v):
    return max(-32767, min(32767, round(v * 32767)))


def dec3n(x, y, z):
    return (round(x * 1023) & 0x7FF) | (round(y * 1023) & 0x7FF) << 11 | (round(z * 511) & 0x3FF) << 22


def vertex_array(count, streams, data=None, stream_offset=None):
    """streams = [(flags, stride, [(semantic, offset, storage, components)])]; data = the vertex bytes, or None
    with stream_offset for a streamed array."""
    out = struct.pack(">II", count, len(streams))
    for flags, stride, elements in streams:
        out += struct.pack(">III", flags, stride, len(elements))
        out += b"".join(struct.pack(">IBBBB", s, o, st, c, s) for s, o, st, c in elements)
    return out + (struct.pack(">I", stream_offset) if stream_offset is not None else data)


def index_array(indices):
    def payload(offset):
        return bytes((-offset) % 4) + struct.pack(f">III{len(indices)}H", len(indices), 1, 2, *indices)
    return payload


def dxt_chain(fmt, w, h, mips):
    block = 8 if fmt == 20 else 16
    return [bytes([(lvl * 16 + k) & 0xFF for k in range(max(1, (max(1, w >> lvl) + 3) // 4) *
                                                       max(1, (max(1, h >> lvl) + 3) // 4) * block)])
            for lvl in range(mips)]


def texture_header(fmt, w, h, mips, full):
    return bytes([0, w.bit_length() - 1, h.bit_length() - 1, 0, mips, fmt, 0, 0, 1]) + struct.pack(">II", full, 0)


# the level
SHARED_ID = bytes(range(1, 17))
MISSING_KEY = "00112233445566778899aabbccddeeff"
QUAD = [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0), (0, 0, 0)]
STREAMED = [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.0, 0.0, 3.0)]


def reference_key(object_id):
    return b"".join(object_id[i:i + 4][::-1] for i in range(0, 16, 4)).hex()


def build(rtti=None):
    """Returns {"level.core", "level.corestream", "shared.core": bytes} and the expected facts."""
    rtti = rtti or schema()
    shared = Writer(rtti)
    lm = dxt_chain(20, 4, 4, 1)
    shared.add("Texture", {"Name": "lightmap", "NameIsIdentifier": 1},
               texture_header(20, 4, 4, 1, 8) + lm[0], inline=[8], object_id=SHARED_ID)

    w = Writer(rtti)
    stream = bytearray()
    # 0: a quad with every attribute (positions s16 in one stream; normal, colour and four UVs in another)
    attrs = b""
    for i, (x, y, z) in enumerate(QUAD):
        attrs += struct.pack(">I", dec3n(0, 0, 1)) + bytes([255, 128, 0, 255])
        attrs += struct.pack(">eeee", (x + 1) / 2, (y + 1) / 2, x * 2, y * 2)
    pos = b"".join(struct.pack(">hhh", *(s16n(c) for c in p)) for p in QUAD)
    va_quad = w.add("VertexArrayResource", {}, vertex_array(
        len(QUAD), [(33, 6, [(0, 0, 1, 3)]), (161, 16, [(6, 0, 6, 1), (7, 4, 4, 4), (8, 8, 3, 4)])], pos + attrs))
    ia_quad = w.add("IndexArrayResource", {}, index_array([0, 1, 2, 0, 2, 3, 0, 0, 1]))
    base = dxt_chain(20, 8, 8, 4)
    tex_base = w.add("Texture", {"Name": "", "NameIsIdentifier": 0},
                     texture_header(20, 8, 8, 4, sum(map(len, base))) + b"".join(base), inline=[sum(map(len, base))])
    detail = dxt_chain(22, 8, 8, 4)
    stream += detail[0]
    tex_detail = w.add("Texture", {"Name": "", "NameIsIdentifier": 0},
                       texture_header(22, 8, 8, 4, sum(map(len, detail))) + struct.pack(">I", 0) +
                       b"".join(detail[1:]), inline=[sum(map(len, detail[1:]))])

    def technique(cull=1, blend=0, depth=1, test=7, ref_value=0, mask=15, kind=17, bindings=()):
        return {"RenderPass": {"UseStencil": 0, "CullMode": cull, "BlendMode": blend, "WriteDepth": depth,
                               "DepthTestFunc": 3, "AlphaTestFunc": test, "AlphaTestValue": ref_value,
                               "ColorMask": mask},
                "TechniqueType": kind,
                "TextureBindings": [{"Sampler": s, "Texture": t, "MipMapBias": 0, "PackedData": 7}
                                    for s, t in bindings]}

    fx_opaque = w.add("RenderEffectResource", {"Name": "rock", "NameIsIdentifier": 1, "RenderTechniques": [
        technique(test=4, ref_value=128, bindings=[("inSampler0", ref(tex_base)), ("inSampler1", ref(tex_detail)),
                                                   ("inSampler_LM", ext(reference_key(SHARED_ID)))])]})
    no_box = box((0, 0, 0), (0, 0, 0))
    prim_quad = w.add("RenderingPrimitiveResource", {
        "VertexArray": ref(va_quad), "IndexArray": ref(ia_quad), "IndexOffset": 0, "BoundingBox": no_box,
        "StartIndex": 0, "EndIndex": 9, "RenderEffects": ref(fx_opaque)})
    mesh_quad = w.add("StaticMeshResource", {
        "Name": "", "NameIsIdentifier": 0, "BoundingBox": box((0, 0, -0.1), (2, 2, 0.1)), "IsSkinned": 0,
        "Primitives": [ref(prim_quad)], "LocalTranslateScale": vec4(1, 1, 0, 1)})
    # 7: a streamed vertex array (one stream: f32 positions, normal, two UVs)
    data = b"".join(struct.pack(">fffI", *p, dec3n(0, -1, 0)) + struct.pack(">ee", p[0] / 2, p[2] / 3)
                    for p in STREAMED)
    va_streamed = w.add("VertexArrayResource", {}, vertex_array(
        len(STREAMED), [(225, 20, [(0, 0, 2, 3), (6, 12, 6, 1), (8, 16, 3, 2)])], stream_offset=len(stream)))
    stream += data
    ia_tri = w.add("IndexArrayResource", {}, index_array([0, 1, 2]))
    fx_glass = w.add("RenderEffectResource", {"Name": "glass", "NameIsIdentifier": 1, "RenderTechniques": [
        technique(cull=0, blend=5, depth=0, kind=18)]})
    prim_tri = w.add("RenderingPrimitiveResource", {
        "VertexArray": ref(va_streamed), "IndexArray": ref(ia_tri), "IndexOffset": 0, "BoundingBox": no_box,
        "StartIndex": 0, "EndIndex": 3, "RenderEffects": ref(fx_glass)})
    fx_occluder = w.add("RenderEffectResource", {"Name": "occluder", "NameIsIdentifier": 1,
                                                 "RenderTechniques": [technique(mask=0)]})
    prim_occluder = w.add("RenderingPrimitiveResource", {
        "VertexArray": ref(va_streamed), "IndexArray": ref(ia_tri), "IndexOffset": 0, "BoundingBox": no_box,
        "StartIndex": 0, "EndIndex": 3, "RenderEffects": ref(fx_occluder)})
    mesh_tri = w.add("StaticMeshResource", {
        "Name": "sheet", "NameIsIdentifier": 1, "BoundingBox": box((0, 0, 0), (2, 0, 3)), "IsSkinned": 0,
        "Primitives": [ref(prim_tri), ref(prim_occluder)], "LocalTranslateScale": vec4(0, 0, 0, 1)})
    lod = w.add("LodMeshResource", {"Name": "", "NameIsIdentifier": 0, "BoundingBox": no_box, "IsSkinned": 0,
                                    "Meshes": [{"Mesh": ref(mesh_tri), "Distance": 10.0},
                                               {"Mesh": ref(mesh_quad), "Distance": 50.0}], "MaxDistance": 60.0})
    turn = matrix([(0, 1, 0, 0), (-1, 0, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)])
    multi = w.add("MultiMeshResource", {"Name": "", "NameIsIdentifier": 0, "BoundingBox": no_box, "IsSkinned": 0,
                                        "Parts": [{"Mesh": ref(mesh_quad), "Transform": translate(0, 0, 5)},
                                                  {"Mesh": ref(lod), "Transform": turn}]})
    scaled = matrix([(0, 2, 0, 0), (-2, 0, 0, 0), (0, 0, 2, 0), (-10, 0, 0, 1)])
    for name, res, orient in (("crate_1", ref(mesh_quad), translate(10, 0, 0)), ("crate_2", ref(mesh_quad), scaled),
                              ("lod", ref(lod), translate(0, 10, 0)), ("multi", ref(multi), translate(0, -10, 0)),
                              ("missing", ext(MISSING_KEY), translate(0, 0, 0))):
        w.add("StaticMeshInstance", {"Orientation": orient, "Name": name, "Resource": res})
    files = {"level.core": w.encode(), "level.corestream": bytes(stream), "shared.core": shared.encode()}
    return files


def psarc(entries, block=64):
    """A small PSARC archive (zlib blocks of `block` bytes) holding {name: bytes}."""
    names = list(entries)
    datas = [("\n".join(names)).encode()] + [entries[n] for n in names]
    blocks, toc, body, first = [], [], b"", 0
    width = 1
    while 256 ** width < block:
        width += 1
    for data in datas:
        offset = body
        chunks = [data[i:i + block] for i in range(0, len(data), block)] or [b""]
        start = len(blocks)
        for chunk in chunks:
            packed = zlib.compress(chunk)
            if len(packed) >= len(chunk):
                packed = chunk
            blocks.append(0 if len(packed) == block else len(packed))
            body += packed
        toc.append((start, len(data), len(offset)))
    toc_len = 32 + 30 * len(datas) + width * len(blocks)
    head = struct.pack(">4sHH4sIIIII", b"PSAR", 1, 4, b"zlib", toc_len, 30, len(datas), block, 1)
    entries_raw = b"".join(bytes(16) + struct.pack(">I", s) + n.to_bytes(5, "big") + (toc_len + o).to_bytes(5, "big")
                           for s, n, o in toc)
    table = b"".join(b.to_bytes(width, "big") for b in blocks)
    return head + entries_raw + table + body


def write(folder):
    os.makedirs(folder, exist_ok=True)
    files = build()
    for name, data in files.items():
        with open(os.path.join(folder, name), "wb") as out:
            out.write(data)
    with open(os.path.join(folder, "rtti.json"), "w", encoding="utf-8") as out:
        json.dump(schema(), out)
    archive = {"LocalCachePS3/lumps/level.core": files["level.core"],
               "LocalCachePS3/lumps/level.corestream": files["level.corestream"],
               "LocalCachePS3/lumps/shared.core": files["shared.core"]}
    with open(os.path.join(folder, "level.psarc"), "wb") as out:
        out.write(psarc(archive))
    return folder


if __name__ == "__main__":
    print(write(sys.argv[1]))
