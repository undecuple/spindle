"""Read a .glb file (standard library only), for checking exports: the JSON chunk and accessor data."""
import json
import struct

COMPONENTS = {5120: ("b", 127.0), 5121: ("B", 255.0), 5122: ("h", 32767.0), 5123: ("H", 65535.0),
              5125: ("I", None), 5126: ("f", None)}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def load(path):
    """Return (json document, binary chunk)."""
    with open(path, "rb") as stream:
        data = stream.read()
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or length != len(data):
        raise ValueError(f"{path}: not a glTF 2.0 binary")
    size, kind = struct.unpack_from("<I4s", data, 12)
    if kind != b"JSON":
        raise ValueError(f"{path}: first chunk is not JSON")
    doc = json.loads(data[20:20 + size])
    rest = 20 + size
    binary = b""
    if rest < len(data):
        bsize, bkind = struct.unpack_from("<I4s", data, rest)
        if bkind == b"BIN\x00":
            binary = data[rest + 8:rest + 8 + bsize]
    return doc, binary


def read(path):
    return load(path)[0]


def accessor(doc, binary, index):
    """Decode accessor index into a list of tuples (normalised integers become 0-1 floats)."""
    acc = doc["accessors"][index]
    view = doc["bufferViews"][acc["bufferView"]]
    fmt, scale = COMPONENTS[acc["componentType"]]
    width = WIDTH[acc["type"]]
    item = struct.calcsize("<" + fmt)
    stride = view.get("byteStride", item * width)
    base = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    rows = []
    for i in range(acc["count"]):
        values = struct.unpack_from(f"<{width}{fmt}", binary, base + i * stride)
        if acc.get("normalized") and scale:
            values = tuple(v / scale for v in values)
        rows.append(values)
    return rows
