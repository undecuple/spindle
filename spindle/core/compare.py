"""Report what changed between two conversion outputs of the same asset set, for example before and after a reader
or export change. Plain Python (standard library only); it never starts Blender.

    python3 spindle/core/compare.py BEFORE AFTER [--json] [--exit-zero] [--ignore PATTERN ...]

BEFORE and AFTER are two output folders, or two files. Assets are matched by their path relative to the folder.
Each asset is summarised by kind, then the summaries are compared part by part:

- glTF (.glb, .gltf with its buffers and images): meshes (primitives, vertex and index counts, a geometry hash over
  positions and index values, an attribute hash over the other vertex data, morph targets, materials used),
  materials (factors, alpha, double-sided, each texture slot's image, UV set and sampler, extras), images (format,
  size, content hash), skins (joint count, joint names, bind matrices), animations (channels, keyframes,
  duration, data hash) and nodes (mesh, skin, transform, extras).
- Neutral scene files (.json with "schema": "spindle/scene"): meshes, materials, textures, skeletons (bone count,
  names, rest matrices), animations (target, fps, tracks, keyframes, duration) and objects.
- Textures (.dds, .png, .jpg): format, size, mip count and pixel hash.
- Anything else (instance-colour sidecars, .blend files): size and content hash.

Parts are matched by name (a repeated name gets "#2", "#3"; an unnamed part is "#INDEX"). Index values are compared,
not their storage, so a mesh with 16-bit and one with 32-bit indices of the same values match. When the bytes differ
but no part does (a storage change, say), the asset is still listed, with its "file" part's content hash. A glTF that
differs only in its "asset" block (the exporter's version string) counts as unchanged. Hashes are the first 16 hex
digits of SHA-256.

Exit codes: 0 no differences (or --exit-zero), 1 differences, 2 bad arguments or a missing folder.
"""
import argparse
import base64
import fnmatch
import hashlib
import json
import os
import struct
import sys

REPORT_SCHEMA = "spindle/asset-changes"
REPORT_VERSION = 1
PART_ORDER = ("mesh", "material", "texture", "image", "skin", "skeleton", "animation", "node", "object", "file")

COMPONENTS = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
PNG_COLOUR = {0: "GRAY", 2: "RGB", 3: "PALETTE", 4: "GRAY_ALPHA", 6: "RGBA"}


def digest(data):
    """The first 16 hex digits of SHA-256 over bytes, or over canonical JSON for anything else."""
    if not isinstance(data, (bytes, bytearray)):
        data = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


def keyed(items, name_of):
    """[(key, item)] with unique keys: the name, "name#2" for a repeat, "#INDEX" for an unnamed item."""
    seen, out = {}, []
    for i, item in enumerate(items):
        name = name_of(item)
        if not isinstance(name, str) or not name:
            key = f"#{i}"
        else:
            seen[name] = seen.get(name, 0) + 1
            key = name if seen[name] == 1 else f"{name}#{seen[name]}"
        out.append((key, item))
    return out


# --- Images -------------------------------------------------------------------------------------------------------

def image_info(data):
    """{"format", "width", "height", ...} for PNG, JPEG and DDS bytes; {"format": "unknown"} otherwise."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 29 and data[12:16] == b"IHDR":
        width, height, depth, colour = struct.unpack_from(">IIBB", data, 16)
        return {"format": f"PNG {PNG_COLOUR.get(colour, colour)}{depth}", "width": width, "height": height}
    if data[:2] == b"\xff\xd8":
        return _jpeg(data)
    if data[:4] == b"DDS " and len(data) >= 128:
        return _dds(data)
    return {"format": "unknown"}


def _jpeg(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            i += 1 if marker == 0xFF else 2
            continue
        size = struct.unpack_from(">H", data, i + 2)[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack_from(">HH", data, i + 5)
            return {"format": "JPEG", "width": width, "height": height}
        i += 2 + size
    return {"format": "JPEG"}


def _dds(data):
    height, width, pitch, depth, mips = struct.unpack_from("<IIIII", data, 12)
    pf_flags, fourcc, bits = struct.unpack_from("<I4sI", data, 80)
    offset = 128
    if pf_flags & 0x4:
        fmt = fourcc.decode("latin-1").rstrip("\x00")
        if fourcc == b"DX10" and len(data) >= 148:
            fmt = f"DXGI {struct.unpack_from('<I', data, 128)[0]}"
            offset = 148
    else:
        masks = struct.unpack_from("<4I", data, 92)
        fmt = f"RGB{bits} " + "/".join(f"{m:x}" for m in masks)
    info = {"format": f"DDS {fmt}", "width": width, "height": height, "mips": max(mips, 1)}
    if depth > 1:
        info["depth"] = depth
    info["pixels"] = digest(data[offset:])
    return info


# --- glTF ---------------------------------------------------------------------------------------------------------

class Gltf:
    """A glTF document with its buffers, from .glb bytes or a .gltf file and the files it names."""

    def __init__(self, path, data):
        self.folder = os.path.dirname(path)
        if data[:4] == b"glTF":
            magic, version, length = struct.unpack_from("<4sII", data, 0)
            if version != 2 or length != len(data):
                raise ValueError("not a glTF 2.0 binary of the stated length")
            size, kind = struct.unpack_from("<I4s", data, 12)
            if kind != b"JSON":
                raise ValueError("the first chunk is not JSON")
            self.doc = json.loads(data[20:20 + size])
            rest, self.glb_bin = 20 + size, b""
            if rest + 8 <= len(data):
                bsize, bkind = struct.unpack_from("<I4s", data, rest)
                if bkind == b"BIN\x00":
                    self.glb_bin = data[rest + 8:rest + 8 + bsize]
        else:
            self.doc, self.glb_bin = json.loads(data.decode("utf-8")), b""
        if not isinstance(self.doc, dict):
            raise ValueError("the glTF JSON is not an object")
        self.buffers = [self._buffer(b) for b in self.doc.get("buffers", [])]

    def _uri(self, uri):
        if uri.startswith("data:"):
            return base64.b64decode(uri.split(",", 1)[1])
        with open(os.path.join(self.folder, uri.replace("%20", " ")), "rb") as stream:
            return stream.read()

    def _buffer(self, buffer):
        return self._uri(buffer["uri"]) if "uri" in buffer else self.glb_bin

    def list(self, key):
        value = self.doc.get(key, [])
        return value if isinstance(value, list) else []

    def name(self, key, index):
        items = self.list(key)
        if not isinstance(index, int) or not 0 <= index < len(items):
            return None
        return items[index].get("name") or f"#{index}"

    def view_bytes(self, index):
        view = self.list("bufferViews")[index]
        start = view.get("byteOffset", 0)
        return self.buffers[view["buffer"]][start:start + view["byteLength"]]

    def rows(self, index):
        """The accessor's elements as one bytes object per element (strides removed), plus its sparse block."""
        acc = self.list("accessors")[index]
        size = struct.calcsize("<" + COMPONENTS[acc["componentType"]]) * WIDTH[acc["type"]]
        count = acc["count"]
        if "bufferView" not in acc:
            data = [bytes(size)] * count
        else:
            view = self.list("bufferViews")[acc["bufferView"]]
            buf = self.buffers[view["buffer"]]
            stride = view.get("byteStride") or size
            base = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
            data = [bytes(buf[base + i * stride:base + i * stride + size]) for i in range(count)]
            if any(len(row) != size for row in data):
                raise ValueError(f"accessor {index} runs past its buffer")
        if "sparse" in acc:
            sparse = acc["sparse"]
            fmt = "<" + COMPONENTS[sparse["indices"]["componentType"]]
            raw_index = self.view_bytes(sparse["indices"]["bufferView"])[sparse["indices"].get("byteOffset", 0):]
            raw_value = self.view_bytes(sparse["values"]["bufferView"])[sparse["values"].get("byteOffset", 0):]
            step = struct.calcsize(fmt)
            for k in range(sparse["count"]):
                target = struct.unpack_from(fmt, raw_index, k * step)[0]
                data[target] = bytes(raw_value[k * size:(k + 1) * size])
        return data

    def values(self, index):
        """The accessor's components as plain numbers, flattened."""
        acc = self.list("accessors")[index]
        fmt = "<" + COMPONENTS[acc["componentType"]] * WIDTH[acc["type"]]
        return [v for row in self.rows(index) for v in struct.unpack(fmt, row)]


def _texture_slot(gltf, info):
    """One material texture slot as text: image name, UV set and sampler settings."""
    if not isinstance(info, dict):
        return None
    textures = gltf.list("textures")
    index = info.get("index")
    if not isinstance(index, int) or not 0 <= index < len(textures):
        return f"missing texture {index}"
    texture = textures[index]
    image = gltf.name("images", texture.get("source"))
    sampler = gltf.list("samplers")[texture["sampler"]] if "sampler" in texture else {}
    wrap = f"{sampler.get('wrapS', 10497)}/{sampler.get('wrapT', 10497)}"
    filters = f"{sampler.get('magFilter', '-')}/{sampler.get('minFilter', '-')}"
    text = f"{image} uv{info.get('texCoord', 0)} wrap {wrap} filter {filters}"
    for key in ("scale", "strength"):
        if key in info:
            text += f" {key} {info[key]}"
    if info.get("extensions"):
        text += f" ext {digest(info['extensions'])}"
    return text


def _extras(fields, item):
    """Extras and extensions as fields: short scalars as they are, anything bigger as a hash."""
    for group in ("extras", "extensions"):
        value = item.get(group)
        if not isinstance(value, dict):
            continue
        for key, inner in sorted(value.items()):
            text = inner if isinstance(inner, (bool, int, float)) or inner is None else None
            if isinstance(inner, str) and len(inner) <= 48:
                text = inner
            fields[f"{group}.{key}"] = text if text is not None else digest(inner)


def gltf_parts(gltf):
    parts = {}
    for key, mesh in keyed(gltf.list("meshes"), lambda m: m.get("name")):
        vertices = indices = targets = 0
        geometry, attributes, names, materials = [], [], set(), []
        for prim in mesh.get("primitives", []):
            attrs = prim.get("attributes", {})
            if "POSITION" in attrs:
                vertices += gltf.list("accessors")[attrs["POSITION"]]["count"]
                geometry.append(digest(b"".join(gltf.rows(attrs["POSITION"]))))
            if "indices" in prim:
                values = gltf.values(prim["indices"])
                indices += len(values)
                geometry.append(digest(list(values)))
            geometry.append(prim.get("mode", 4))
            for name in sorted(attrs):
                if name != "POSITION":
                    names.add(name)
                    attributes.append((name, digest(b"".join(gltf.rows(attrs[name])))))
            for target in prim.get("targets", []):
                targets += 1
                attributes.append(sorted((n, digest(b"".join(gltf.rows(a)))) for n, a in target.items()))
            materials.append(gltf.name("materials", prim.get("material")))
        fields = {"primitives": len(mesh.get("primitives", [])), "vertices": vertices, "indices": indices,
                  "geometry": digest(geometry), "attributes": " ".join(sorted(names)),
                  "attribute data": digest(attributes), "materials": ", ".join(str(m) for m in materials)}
        if targets:
            fields["morph targets"] = targets
        _extras(fields, mesh)
        parts[("mesh", key)] = fields
    for key, mat in keyed(gltf.list("materials"), lambda m: m.get("name")):
        pbr = mat.get("pbrMetallicRoughness", {})
        fields = {"base_color": pbr.get("baseColorFactor", [1, 1, 1, 1]),
                  "metallic": pbr.get("metallicFactor", 1), "roughness": pbr.get("roughnessFactor", 1),
                  "emissive": mat.get("emissiveFactor", [0, 0, 0]), "alpha_mode": mat.get("alphaMode", "OPAQUE"),
                  "alpha_cutoff": mat.get("alphaCutoff", 0.5) if mat.get("alphaMode") == "MASK" else None,
                  "double_sided": mat.get("doubleSided", False)}
        slots = {"base_color_texture": pbr.get("baseColorTexture"),
                 "metallic_roughness_texture": pbr.get("metallicRoughnessTexture"),
                 "normal_texture": mat.get("normalTexture"), "occlusion_texture": mat.get("occlusionTexture"),
                 "emissive_texture": mat.get("emissiveTexture")}
        for slot, info in slots.items():
            fields[slot] = _texture_slot(gltf, info)
        _extras(fields, mat)
        parts[("material", key)] = fields
    for key, image in keyed(gltf.list("images"), lambda im: im.get("name") or im.get("uri", "")[:80]):
        if "bufferView" in image:
            data = gltf.view_bytes(image["bufferView"])
        elif "uri" in image:
            try:
                data = gltf._uri(image["uri"])
            except OSError:
                parts[("image", key)] = {"uri": image["uri"], "content": "missing file"}
                continue
        else:
            data = b""
        fields = dict(image_info(data))
        fields.update(mime=image.get("mimeType"), content=digest(data))
        parts[("image", key)] = fields
    nodes = gltf.list("nodes")
    for key, skin in keyed(gltf.list("skins"), lambda s: s.get("name")):
        joints = [gltf.name("nodes", j) for j in skin.get("joints", [])]
        fields = {"joints": len(joints), "joint names": digest(joints),
                  "bind matrices": digest(b"".join(gltf.rows(skin["inverseBindMatrices"])))
                  if "inverseBindMatrices" in skin else None,
                  "skeleton root": gltf.name("nodes", skin.get("skeleton"))}
        parts[("skin", key)] = fields
    for key, anim in keyed(gltf.list("animations"), lambda a: a.get("name")):
        samplers = anim.get("samplers", [])
        keyframes, duration, data, targets = 0, 0.0, [], set()
        for sampler in samplers:
            times = gltf.values(sampler["input"])
            keyframes += len(times)
            if times:
                duration = max(duration, max(times) - min(times))
            data.append((sampler.get("interpolation", "LINEAR"), digest(b"".join(gltf.rows(sampler["input"]))),
                         digest(b"".join(gltf.rows(sampler["output"])))))
        channels = []
        for channel in anim.get("channels", []):
            target = channel.get("target", {})
            targets.add(target.get("node"))
            channels.append((gltf.name("nodes", target.get("node")), target.get("path"), channel.get("sampler")))
        fields = {"channels": len(channels), "targets": len(targets), "keyframes": keyframes,
                  "duration": round(duration, 6), "channel map": digest(channels), "data": digest(data)}
        _extras(fields, anim)
        parts[("animation", key)] = fields
    for key, node in keyed(nodes, lambda n: n.get("name")):
        fields = {"mesh": gltf.name("meshes", node.get("mesh")), "skin": gltf.name("skins", node.get("skin")),
                  "children": len(node.get("children", [])),
                  "translation": node.get("translation", [0, 0, 0]),
                  "rotation": node.get("rotation", [0, 0, 0, 1]), "scale": node.get("scale", [1, 1, 1])}
        if "matrix" in node:
            fields["matrix"] = node["matrix"]
        if "camera" in node:
            fields["camera"] = digest(gltf.list("cameras")[node["camera"]])
        _extras(fields, node)
        parts[("node", key)] = fields
    content = dict(gltf.doc)
    content.pop("asset", None)
    parts[("file", "content")] = {"content": digest([digest(content)] + [digest(b) for b in gltf.buffers])}
    return parts


# --- Neutral scenes -----------------------------------------------------------------------------------------------

def scene_parts(scene):
    parts = {}

    def named(key, index):
        items = scene.get(key) or []
        if not isinstance(index, int) or not 0 <= index < len(items):
            return None
        return items[index].get("name") or f"#{index}"

    def plain(item, skip):
        fields = {}
        for name, value in sorted(item.items()):
            if name in skip:
                continue
            if isinstance(value, (list, dict)) and len(json.dumps(value)) > 64:
                value = digest(value)
            fields[name] = value
        return fields

    for key, tex in keyed(scene.get("textures") or [], lambda t: t.get("name")):
        parts[("texture", key)] = plain(tex, {"name"})
    for key, mat in keyed(scene.get("materials") or [], lambda m: m.get("name")):
        fields = plain(mat, {"name", "base_color_texture", "normal_texture", "textures"})
        fields["base_color_texture"] = named("textures", mat.get("base_color_texture"))
        fields["normal_texture"] = named("textures", mat.get("normal_texture"))
        for i, slot in enumerate(mat.get("textures") or []):
            rest = {k: v for k, v in sorted(slot.items()) if k != "texture"}
            fields[f"slot {i}"] = f"{named('textures', slot.get('texture'))} {json.dumps(rest, sort_keys=True)}"
        parts[("material", key)] = fields
    for key, mesh in keyed(scene.get("meshes") or [], lambda m: m.get("name")):
        faces = mesh.get("faces") or []
        skin = mesh.get("skin")
        fields = {"vertices": len(mesh.get("positions") or []), "faces": len(faces),
                  "corners": sum(len(f) for f in faces),
                  "geometry": digest([mesh.get("positions"), faces]),
                  "attributes": " ".join(k for k in ("normals", "uvs", "colors", "skin") if mesh.get(k)),
                  "attribute data": digest([mesh.get(k) for k in ("normals", "uvs", "colors", "skin")]),
                  "uv layers": len(mesh.get("uvs") or []),
                  "face materials": digest([named("materials", m) for m in mesh.get("face_materials") or []]),
                  "skeleton": named("skeletons", skin.get("skeleton")) if isinstance(skin, dict) else None}
        fields.update(plain(mesh, {"name", "positions", "faces", "normals", "uvs", "colors", "skin",
                                   "face_materials"}))
        parts[("mesh", key)] = fields
    for key, skel in keyed(scene.get("skeletons") or [], lambda s: s.get("name")):
        bones = skel.get("bones") or []
        parts[("skeleton", key)] = {
            "bones": len(bones), "bone names": digest([b.get("name") for b in bones]),
            "hierarchy": digest([b.get("parent") for b in bones]),
            "rest": digest([[b.get("matrix"), b.get("length", 0.1)] for b in bones])}
    for key, anim in keyed(scene.get("animations") or [], lambda a: a.get("name")):
        tracks = anim.get("tracks") or []
        frames = [f for t in tracks for f in (t.get("frames") or [])]
        fps = anim.get("fps", 30)
        target = (f"skeleton {named('skeletons', anim['skeleton'])}" if anim.get("skeleton") is not None
                  else f"object {named('objects', anim.get('object'))}")
        parts[("animation", key)] = {
            "target": target, "fps": fps, "tracks": len(tracks), "keyframes": len(frames),
            "duration": round((max(frames) - min(frames)) / fps, 6) if frames and fps else 0,
            "track map": digest([(t.get("bone"), sorted(k for k in t if k not in ("bone", "frames")))
                                 for t in tracks]),
            "data": digest(tracks)}
    for key, obj in keyed(scene.get("objects") or [], lambda o: o.get("name")):
        fields = {"mesh": named("meshes", obj.get("mesh")), "skeleton": named("skeletons", obj.get("skeleton")),
                  "armature": named("objects", obj.get("armature")), "parent": named("objects", obj.get("parent"))}
        fields.update(plain(obj, {"name", "mesh", "skeleton", "armature", "parent"}))
        parts[("object", key)] = fields
    rest = {k: v for k, v in scene.items() if k not in ("textures", "materials", "meshes", "skeletons",
                                                        "animations", "objects")}
    parts[("file", "content")] = {"content": digest(scene), "header": digest(rest)}
    return parts


# --- Assets -------------------------------------------------------------------------------------------------------

def summarise(path):
    """{"kind", "size", "sha256", "parts": {(type, name): {field: value}}} for one output file."""
    with open(path, "rb") as stream:
        data = stream.read()
    summary = {"kind": "file", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".glb", ".gltf"):
            summary["kind"] = "gltf"
            summary["parts"] = gltf_parts(Gltf(path, data))
            return summary
        if ext in (".dds", ".png", ".jpg", ".jpeg"):
            summary["kind"] = "texture"
            fields = image_info(data)
            fields["content"] = digest(data)
            summary["parts"] = {("texture", os.path.basename(path)): fields}
            return summary
        if ext == ".json" and data.lstrip()[:1] == b"{":
            doc = json.loads(data.decode("utf-8"))
            if isinstance(doc, dict) and doc.get("schema") == "spindle/scene":
                summary["kind"] = "scene"
                summary["parts"] = scene_parts(doc)
                return summary
    except (ValueError, KeyError, IndexError, TypeError, OSError, struct.error, UnicodeDecodeError) as error:
        summary["kind"] = "unreadable"
        summary["error"] = f"{type(error).__name__}: {error}"
    summary["parts"] = {("file", "content"): {"size": len(data), "content": digest(data)}}
    if "error" in summary:
        summary["parts"][("file", "content")]["error"] = summary["error"]
    return summary


def file_sha256(path):
    sha = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def assets(root, ignore=()):
    """{relative path: absolute path} for every regular file under root (or root itself when it is a file)."""
    if os.path.isfile(root):
        return {os.path.basename(root): root}
    found = {}
    for folder, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if os.path.isfile(path) and not any(fnmatch.fnmatch(rel, p) for p in ignore):
                found[rel] = path
    return found


def _order(part):
    kind, name = part
    return (PART_ORDER.index(kind) if kind in PART_ORDER else len(PART_ORDER), kind, name)


def compare_parts(before, after):
    """[{"type", "name", "change", ...}] for parts that were added, removed or changed. A changed "file" part
    (the whole-content hash) is listed only when nothing more specific changed."""
    out, file_change = [], None
    for part in sorted(set(before) | set(after), key=_order):
        old, new = before.get(part), after.get(part)
        entry = {"type": part[0], "name": part[1]}
        if old is None:
            entry.update(change="added", after=new)
        elif new is None:
            entry.update(change="removed", before=old)
        elif old != new:
            fields = {k: {"before": old.get(k), "after": new.get(k)}
                      for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)}
            entry.update(change="changed", fields=fields)
        else:
            continue
        if part[0] == "file" and entry["change"] == "changed":
            file_change = entry
        else:
            out.append(entry)
    if not out and file_change:
        out.append(file_change)
    return out


def compare(before, after, ignore=()):
    """Compare two output folders (or files). Returns the report dict (schema spindle/asset-changes)."""
    if os.path.isfile(before) and os.path.isfile(after):
        key = os.path.basename(after)
        old, new = {key: before}, {key: after}
    else:
        old, new = assets(before, ignore), assets(after, ignore)
    report = {"schema": REPORT_SCHEMA, "version": REPORT_VERSION, "before": str(before), "after": str(after),
              "added": [], "removed": [], "changed": [], "unchanged": 0}
    for rel in sorted(set(old) | set(new)):
        if rel not in old:
            report["added"].append({"asset": rel, "kind": summarise(new[rel])["kind"]})
            continue
        if rel not in new:
            report["removed"].append({"asset": rel, "kind": summarise(old[rel])["kind"]})
            continue
        if file_sha256(old[rel]) == file_sha256(new[rel]):
            report["unchanged"] += 1
            continue
        a, b = summarise(old[rel]), summarise(new[rel])
        parts = compare_parts(a["parts"], b["parts"])
        if a["kind"] != b["kind"]:
            parts.insert(0, {"type": "file", "name": "kind", "change": "changed",
                             "fields": {"kind": {"before": a["kind"], "after": b["kind"]}}})
        if not parts:
            report["unchanged"] += 1
            continue
        entry = {"asset": rel, "kind": b["kind"], "parts": parts}
        for label, summary in (("before_error", a), ("after_error", b)):
            if "error" in summary:
                entry[label] = summary["error"]
        report["changed"].append(entry)
    report["differences"] = len(report["added"]) + len(report["removed"]) + len(report["changed"])
    return report


# --- Output -------------------------------------------------------------------------------------------------------

def _value(value):
    if isinstance(value, bool) or value is None:
        return str(value).lower() if value is not None else "none"
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, list):
        return "[" + ", ".join(_value(v) for v in value) + "]"
    return str(value)


def _fields(fields):
    return "; ".join(f"{k} {_value(v)}" for k, v in fields.items())


def text(report):
    lines = [f"spindle compare: {report['before']} -> {report['after']}"]
    for entry in report["added"]:
        lines.append(f"added    {entry['asset']} ({entry['kind']})")
    for entry in report["removed"]:
        lines.append(f"removed  {entry['asset']} ({entry['kind']})")
    for entry in report["changed"]:
        lines.append(f"changed  {entry['asset']} ({entry['kind']})")
        for label in ("before_error", "after_error"):
            if label in entry:
                lines.append(f"  {label.replace('_', ' ')}: {entry[label]}")
        for part in entry["parts"]:
            head = f"  {part['type']} {part['name']!r}"
            if part["change"] == "added":
                lines.append(f"{head}: added ({_fields(part['after'])})")
            elif part["change"] == "removed":
                lines.append(f"{head}: removed ({_fields(part['before'])})")
            else:
                changes = "; ".join(f"{k} {_value(v['before'])} -> {_value(v['after'])}"
                                    for k, v in part["fields"].items())
                lines.append(f"{head}: {changes}")
    lines.append(f"summary: {len(report['added'])} added, {len(report['removed'])} removed, "
                 f"{len(report['changed'])} changed, {report['unchanged']} unchanged")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("before", help="the earlier output folder (or file)")
    parser.add_argument("after", help="the later output folder (or file)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON (spindle/asset-changes)")
    parser.add_argument("--exit-zero", action="store_true", help="exit 0 even when something differs")
    parser.add_argument("--ignore", action="append", default=[], metavar="PATTERN",
                        help="skip assets whose relative path matches this glob, for example '*.blend'")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return 2 if stop.code else 0
    for path in (args.before, args.after):
        if not os.path.exists(path):
            print(f"compare: {path}: no such file or folder", file=sys.stderr)
            return 2
    if os.path.isfile(args.before) != os.path.isfile(args.after):
        print("compare: give two folders or two files", file=sys.stderr)
        return 2
    report = compare(args.before, args.after, args.ignore)
    if args.json:
        print(json.dumps(report, indent=1, sort_keys=True))
    else:
        sys.stdout.write(text(report))
    return 1 if report["differences"] and not args.exit_zero else 0


if __name__ == "__main__":
    sys.exit(main())
