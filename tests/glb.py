"""Read a .glb file (standard library only), for checking exports: the JSON chunk and accessor data."""
import json
import struct

COMPONENTS = {5120: ("b", 127.0), 5121: ("B", 255.0), 5122: ("h", 32767.0), 5123: ("H", 65535.0),
              5125: ("I", None), 5126: ("f", None)}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def load(path):
    """Return (json document, binary chunk)."""
    with open(path, "rb") as stream:
        return parse(stream.read(), path)


def parse(data, name="GLB bytes"):
    """(json document, binary chunk) of GLB bytes already read."""
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or length != len(data):
        raise ValueError(f"{name}: not a glTF 2.0 binary")
    size, kind = struct.unpack_from("<I4s", data, 12)
    if kind != b"JSON":
        raise ValueError(f"{name}: first chunk is not JSON")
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


def skin_problems(doc, node_name, joint_names):
    """What is wrong with one node's skin binding in an exported document: [] when the node named node_name has a
    skin whose joints are the nodes named joint_names, and every primitive of its mesh has JOINTS_0 and WEIGHTS_0."""
    nodes = [n for n in doc.get("nodes", []) if n.get("name") == node_name]
    if len(nodes) != 1:
        return [f"expected one node {node_name!r}, found {len(nodes)}"]
    node, problems = nodes[0], []
    if "skin" not in node:
        problems.append(f"node {node_name!r} has no skin")
    else:
        joints = sorted(doc["nodes"][j].get("name") for j in doc["skins"][node["skin"]]["joints"])
        if joints != sorted(joint_names):
            problems.append(f"node {node_name!r} skin joints {joints}")
    if "mesh" not in node:
        return problems + [f"node {node_name!r} has no mesh"]
    for k, primitive in enumerate(doc["meshes"][node["mesh"]]["primitives"]):
        for attribute in ("JOINTS_0", "WEIGHTS_0"):
            if attribute not in primitive.get("attributes", {}):
                problems.append(f"node {node_name!r} primitive {k} has no {attribute}")
    return problems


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
