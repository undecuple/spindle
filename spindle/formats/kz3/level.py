"""Turn decoded KZ3 level cores into a neutral Spindle scene.

What is read (each step strict: a broken payload raises FormatError; a part the reader does not take yet is left out
and counted on the level's root object, never guessed):
- StaticMeshInstance objects of the main core, placed by their Orientation (a 4x4 matrix, columns 0-2 the basis,
  column 3 the translation), parented to one root object that carries the counts;
- their meshes: StaticMeshResource (primitives with vertex and index arrays), LodMeshResource (the first level,
  ASSUMPTION: the most detailed one, as the Hammer proof of concept uses it) and MultiMeshResource (one child
  object per part, placed by the part's Transform);
- materials from each primitive's RenderEffectResource (its first technique: render pass state and texture
  bindings);
- textures (DXT1/3/5) written as DDS files into the folder given by the "textures" option, named after the level
  (kz3_<level>_<index>.dds, kz3_<level>__<shared core>_<index>.dds; "_data" before the extension for non-colour
  use), so several levels can share one folder. A file is created once: one that already holds the same bytes is
  reused, and one with other bytes (an unrelated or edited file) stops the read; it is never overwritten.

Objects that share a mesh resource share one scene mesh, so Blender and the exported glTF keep the instancing.
"""
import math
import os
import re
from collections import Counter

from ...core import files as _files
from . import geometry, textures
from .rttibin import FormatError, enum_name, enum_number, reference_key

MESH_CLASSES = ("StaticMeshResource", "LodMeshResource", "MultiMeshResource")
PRIMITIVE_CLASSES = ("RenderingPrimitiveResource", "PrimitiveResource")
# ELayerOperation -> the neutral blend mode (Mul2x / AlphaMul2x double the result: the raw value is kept as well)
BLEND = {1: "MULTIPLY", 2: "MULTIPLY", 3: "ADD", 5: "ALPHA", 6: "MULTIPLY", 7: "MULTIPLY", 8: "ADD",
         11: "PREMULTIPLIED"}
GREATER, GREATER_EQUAL = 4, 6  # EAlphaDepth
BASE_SAMPLER, LIGHTMAP_SAMPLER = "inSampler0", "inSampler_LM"
BOUNDS_TOLERANCE = 0.02
MAX_DEPTH = 16


class LoadedFile:
    def __init__(self, key, name, core, load_stream):
        self.key, self.name, self.objects, self.ids = key, name, core.objects, core.ids
        self._load_stream, self._stream = load_stream, None
        for obj in self.objects:
            obj.file = self

    def stream(self, offset, size):
        if self._stream is None:
            self._stream = self._load_stream()
            if self._stream is None:
                raise FormatError(f"{self.name}: streamed data but no .corestream next to it")
        if offset + size > len(self._stream):
            raise FormatError(f"{self.name}: read of {size} bytes at {offset:#x} runs past the .corestream")
        return self._stream[offset:offset + size]


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _xyz(v):
    return v["X"], v["Y"], v["Z"]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _quaternion(x, y, z):
    """[w, x, y, z] of the rotation whose columns are the unit vectors x, y, z."""
    m00, m01, m02 = x[0], y[0], z[0]
    m10, m11, m12 = x[1], y[1], z[1]
    m20, m21, m22 = x[2], y[2], z[2]
    trace = m00 + m11 + m22
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2
        q = (0.25 * s, (m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s)
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        q = ((m21 - m12) / s, 0.25 * s, (m01 + m10) / s, (m02 + m20) / s)
    elif m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        q = ((m02 - m20) / s, (m01 + m10) / s, 0.25 * s, (m12 + m21) / s)
    else:
        s = math.sqrt(1.0 + m22 - m00 - m11) * 2
        q = ((m10 - m01) / s, (m02 + m20) / s, (m12 + m21) / s, 0.25 * s)
    n = math.sqrt(sum(c * c for c in q))
    return [c / n for c in q]


def transform(matrix):
    """(translation, rotation [w, x, y, z], scale, sheared) of a ProjMatrix {Col0..Col3}."""
    try:
        x, y, z, t = (_xyz(matrix[f"Col{i}"]) for i in range(4))
    except (KeyError, TypeError):
        raise FormatError("a transform without Col0..Col3") from None
    if not all(math.isfinite(v) for v in (*x, *y, *z, *t)):
        raise FormatError("a transform with non-finite values")
    sx, sy, sz = (math.sqrt(_dot(v, v)) for v in (x, y, z))
    if min(sx, sy, sz) < 1e-9:
        raise FormatError("a transform with a zero scale")
    if _dot(_cross(x, y), z) < 0:
        sx, x = -sx, tuple(-v for v in x)
    xn, yn, zn = (tuple(c / abs(s) for c in v) for v, s in ((x, sx), (y, sy), (z, sz)))
    sheared = max(abs(_dot(xn, yn)), abs(_dot(yn, zn)), abs(_dot(xn, zn))) > 1e-3
    return list(t), _quaternion(xn, yn, zn), [sx, sy, sz], sheared


class Level:
    def __init__(self, files, texture_dir=None, keep_occluders=False):
        self.files, self.main = files, files[0]
        self.texture_dir = texture_dir
        self.name = "level"  # build() sets the level's own name; texture file names start with it
        self.keep_occluders = keep_occluders
        self.counts = Counter()
        self.unresolved = set()
        self.external = {}
        for f in files:
            for obj, (object_id, _) in zip(f.objects, f.ids):
                if any(object_id):
                    self.external.setdefault(reference_key(object_id), obj)
        self.textures, self.materials, self.meshes, self.objects = [], [], [], []
        self._mesh_cache, self._material_cache, self._texture_cache = {}, {}, {}
        self._vertex_cache, self._index_cache = {}, {}

    # references
    def resolve(self, ref, owner):
        if not isinstance(ref, dict):
            return None
        target = ref.get("ref")
        if isinstance(target, int):
            return owner.file.objects[target]
        if target == "external":
            obj = self.external.get(str(ref.get("hash", "")).lower())
            if obj is None:
                self.unresolved.add(ref.get("hash"))
            return obj
        return None

    def count(self, what, n=1):
        self.counts[what] += n

    # scene
    def build(self, name):
        self.name = name
        root = self._add_object({"name": name})
        instances = [o for o in self.main.objects if o.cls == "StaticMeshInstance"]
        for obj in instances:
            resource = self.resolve(obj.get("Resource"), obj)
            if resource is None:
                self.count("instances without a readable mesh resource")
                continue
            props = {"kz3_object": f"{obj.file.key}:{obj.index}"}
            if obj.get("Name"):
                props["kz3_name"] = obj["Name"]
            label = obj.get("Name") or f"instance_{obj.index}"
            if self._place(resource, obj["Orientation"], label, root, props, 0):
                self.count("instances placed")
        self.count("instances in the core", len(instances))
        self.count("external references not resolved", len(self.unresolved))
        props = {"kz3_source": self.main.name, "kz3_shared_cores": len(self.files) - 1}
        for what, n in sorted(self.counts.items()):
            props["kz3_" + _slug(what)] = n
        self.objects[root]["properties"] = props
        return {"schema": "spindle/scene", "version": 1, "name": name, "units": {"up": "Z", "scale": 1.0},
                "textures": self.textures, "materials": self.materials, "meshes": self.meshes,
                "objects": self.objects}

    def _add_object(self, spec):
        self.objects.append(spec)
        return len(self.objects) - 1

    def _place(self, resource, matrix, label, parent, props, depth):
        if depth > MAX_DEPTH:
            raise FormatError("mesh resources nest too deeply (a reference cycle?)")
        while resource is not None and resource.cls == "LodMeshResource":
            depth += 1  # each LOD hop counts, so a LOD that names itself stops instead of looping
            if depth > MAX_DEPTH:
                raise FormatError("mesh resources nest too deeply (a reference cycle?)")
            parts = resource.get("Meshes") or []
            if not parts:
                self.count("LOD meshes without levels")
                return False
            props = dict(props, kz3_lod_levels=len(parts))
            resource = self.resolve(parts[0].get("Mesh"), resource)
        if resource is None:
            self.count("mesh references not resolved")
            return False
        translation, rotation, scale, sheared = transform(matrix)
        if sheared:
            self.count("sheared transforms (shear left out)")
        spec = {"name": label, "parent": parent, "translation": translation, "rotation": rotation, "scale": scale,
                "properties": dict(props, kz3_resource=f"{resource.file.key}:{resource.index}",
                                   kz3_class=resource.cls)}
        if resource.cls == "StaticMeshResource":
            mesh = self._mesh(resource)
            if mesh is None:
                return False
            spec["mesh"] = mesh
            self._add_object(spec)
            return True
        if resource.cls == "MultiMeshResource":
            index = self._add_object(spec)
            placed = 0
            for i, part in enumerate(resource.get("Parts") or []):
                child = self.resolve(part.get("Mesh"), resource)
                if child is None:
                    self.count("mesh references not resolved")
                    continue
                placed += self._place(child, part["Transform"], f"{label}.{i}", index, {}, depth + 1)
            return placed > 0
        self.count(f"mesh class {resource.cls} (not read yet)")
        return False

    # buffers
    def _vertices(self, va):
        key = id(va)
        if key not in self._vertex_cache:
            if va.cls != "VertexArrayResource" or va.blob is None:
                raise FormatError(f"{va.file.name}: object {va.index} is a {va.cls}, not a vertex array")
            try:
                self._vertex_cache[key] = geometry.decode_vertices(va.blob, va.file.stream)
            except FormatError as error:
                raise FormatError(f"{va.file.name}: vertex array {va.index}: {error}") from None
        return self._vertex_cache[key]

    def _indices(self, ia):
        key = id(ia)
        if key not in self._index_cache:
            if ia.cls != "IndexArrayResource" or ia.blob is None:
                raise FormatError(f"{ia.file.name}: object {ia.index} is a {ia.cls}, not an index array")
            try:
                indices, flag = geometry.decode_indices(ia.blob, ia.end)
            except FormatError as error:
                raise FormatError(f"{ia.file.name}: index array {ia.index}: {error}") from None
            if flag:
                self.count("index arrays with topology flag 0x80")
            self._index_cache[key] = indices
        return self._index_cache[key]

    # meshes
    def _mesh(self, res):
        key = id(res)
        if key in self._mesh_cache:
            return self._mesh_cache[key]
        try:
            mesh = self._read_mesh(res)
        except FormatError as error:
            raise FormatError(f"{res.file.name}: mesh {res.index}: {error}") from None
        index = None
        if mesh is not None:
            self.meshes.append(mesh)
            index = len(self.meshes) - 1
            self.count("meshes")
        self._mesh_cache[key] = index
        return index

    def _read_mesh(self, res):
        lts = res.get("LocalTranslateScale")
        box = res.get("BoundingBox")
        if not lts or not box:
            raise FormatError("a static mesh without LocalTranslateScale or BoundingBox")
        offset, scale = _xyz(lts), lts["W"]
        low, high = _xyz(box["Min"]), _xyz(box["Max"])
        tolerance = BOUNDS_TOLERANCE + 1e-4 * max(abs(v) for v in (*low, *high))
        positions, normals, colors, diffuse, lightmap = [], [], [], [], []
        faces, face_materials = [], []
        vertex_index = {}
        read = 0
        for ref in res.get("Primitives") or []:
            prim = self.resolve(ref, res)
            if prim is None:
                self.count("primitives not resolved")
                continue
            if prim.cls not in PRIMITIVE_CLASSES:
                raise FormatError(f"primitive slot holds a {prim.cls}")
            effect = self.resolve(prim.get("RenderEffects"), prim)
            techniques = effect.get("RenderTechniques") or [] if effect is not None else []
            if (not self.keep_occluders and techniques
                    and all(t["RenderPass"]["ColorMask"] == 0 for t in techniques)):
                self.count("depth-only primitives (occluders, left out)")
                continue
            va, ia = self.resolve(prim.get("VertexArray"), prim), self.resolve(prim.get("IndexArray"), prim)
            if va is None or ia is None:
                self.count("primitives with buffers not resolved")
                continue
            array, indices = self._vertices(va), self._indices(ia)
            start, end, base = prim["StartIndex"], prim["EndIndex"], prim["IndexOffset"]
            if not 0 <= start <= end <= len(indices) or (end - start) % 3:
                raise FormatError(f"primitive {prim.index}: index range {start}..{end} of {len(indices)}")
            ids = indices[start:end]
            if not ids:
                continue
            if base < 0 or base + max(ids) >= array.count:
                raise FormatError(f"primitive {prim.index}: indices reach past the vertex array")
            attrs = array.attributes
            if geometry.POSITION not in attrs:
                raise FormatError(f"primitive {prim.index}: its vertex array has no positions")
            used = sorted(set(ids))
            points = {}
            for i in used:
                p = attrs[geometry.POSITION][base + i]
                point = tuple(o + c * scale for o, c in zip(offset, p))
                if not all(math.isfinite(c) and lo - tolerance <= c <= hi + tolerance
                           for lo, c, hi in zip(low, point, high)):
                    break
                points[i] = point
            else:
                material = self._material(effect)
                uv = attrs.get(geometry.UV)
                width = len(uv[0]) if uv else 0
                if uv and width not in (2, 4):
                    self.count("UV layouts not read")
                    uv = None
                color = attrs.get(geometry.COLOR)
                if color and len(color[0]) != 4:
                    self.count("colour layouts not read")
                    color = None
                normal = attrs.get(geometry.NORMAL)
                for i in used:
                    key = (id(va), base + i)
                    if key in vertex_index:
                        continue
                    vertex_index[key] = len(positions)
                    positions.append(list(points[i]))
                    v = base + i
                    n = normal[v] if normal else None
                    length = math.sqrt(_dot(n, n)) if n else 0.0
                    normals.append([c / length for c in n] if length > 1e-6 else None)
                    colors.append(list(color[v]) if color else None)
                    if uv and width == 2:
                        # ASSUMPTION (as the Hammer proof of concept): two-component UVs are stored with v down.
                        diffuse.append([uv[v][0], 1.0 - uv[v][1]])
                        lightmap.append(None)
                    elif uv:
                        # ASSUMPTION: four components are (lightmap u, v, diffuse u, v), both with v up. The first
                        # pair stays inside 0-1 and the second tiles, on every array checked.
                        diffuse.append([uv[v][2], uv[v][3]])
                        lightmap.append([uv[v][0], uv[v][1]])
                    else:
                        diffuse.append(None)
                        lightmap.append(None)
                for t in range(0, len(ids), 3):
                    a, b, c = (vertex_index[(id(va), base + i)] for i in ids[t:t + 3])
                    if a == b or b == c or a == c:
                        self.count("degenerate triangles dropped")
                        continue
                    faces.append([a, b, c])
                    face_materials.append(material)
                read += 1
                continue
            self.count("primitives outside their bounding box (not read)")
        if not faces:
            self.count("meshes with nothing readable")
            return None
        self.count("primitives read", read)
        self.count("triangles", len(faces))
        mesh = {"name": res.get("Name") or f"mesh_{res.file.key}_{res.index}", "positions": positions,
                "faces": faces, "face_materials": face_materials,
                "properties": {"kz3_object": f"{res.file.key}:{res.index}", "kz3_primitives": read}}
        if all(n is not None for n in normals):
            mesh["normals"] = normals
        elif any(n is not None for n in normals):
            self.count("meshes with partial normals (normals left out)")
        if any(c is not None for c in colors):
            mesh["colors"] = [c if c is not None else [1.0, 1.0, 1.0, 1.0] for c in colors]
        if any(u is not None for u in diffuse) or any(u is not None for u in lightmap):
            mesh["uvs"] = [[u if u is not None else [0.0, 0.0] for u in diffuse]]
            if any(u is not None for u in lightmap):
                mesh["uvs"].append([u if u is not None else [0.0, 0.0] for u in lightmap])
            mesh["properties"]["kz3_uv_layers"] = "diffuse" if len(mesh["uvs"]) == 1 else "diffuse,lightmap"
        return mesh

    # materials and textures
    def _material(self, effect):
        key = id(effect) if effect is not None else None
        if key in self._material_cache:
            return self._material_cache[key]
        if effect is None or effect.cls != "RenderEffectResource":
            spec = {"name": "kz3_no_effect", "properties": {"kz3_effect": "none"}}
        else:
            spec = self._effect_material(effect)
        self.materials.append(spec)
        self._material_cache[key] = len(self.materials) - 1
        return self._material_cache[key]

    def _effect_material(self, effect):
        name = effect.get("Name") or f"effect_{effect.file.key}_{effect.index}"
        props = {"kz3_effect": f"{effect.file.key}:{effect.index}"}
        spec = {"name": name, "properties": props}
        techniques = effect.get("RenderTechniques") or []
        props["kz3_techniques"] = len(techniques)
        if not techniques:
            return spec
        tech = techniques[0]
        rp = tech["RenderPass"]
        technique = enum_name(tech.get("TechniqueType"))
        props.update(kz3_technique=str(technique), kz3_cull=str(enum_name(rp["CullMode"])),
                     kz3_blend=str(enum_name(rp["BlendMode"])), kz3_alpha_test=str(enum_name(rp["AlphaTestFunc"])),
                     kz3_alpha_ref=rp["AlphaTestValue"], kz3_depth_test=str(enum_name(rp["DepthTestFunc"])),
                     kz3_color_mask=rp["ColorMask"])
        spec["double_sided"] = enum_number(rp["CullMode"]) == 0
        spec["depth_write"] = bool(rp["WriteDepth"])
        blend = enum_number(rp["BlendMode"])
        test = enum_number(rp["AlphaTestFunc"])
        if test in (GREATER, GREATER_EQUAL):
            spec["alpha_mode"] = "CLIP"
            spec["alpha_cutoff"] = rp["AlphaTestValue"] / 255
            spec["alpha_compare"] = "GREATER" if test == GREATER else "GEQUAL"
        elif blend in BLEND:
            spec["alpha_mode"] = "BLEND"
        if blend in BLEND:
            spec["blend"] = {"mode": BLEND[blend], "raw": {"BlendMode": blend}}
        slots, samplers, base = [], [], False
        for binding in tech.get("TextureBindings") or []:
            sampler = binding.get("Sampler", "")
            samplers.append(sampler)
            tex = self.resolve(binding.get("Texture"), effect)
            if tex is None:
                self.count("texture bindings not resolved")
                continue
            if tex.cls != "Texture":
                self.count(f"texture bindings to a {tex.cls} (not read)")
                continue
            role = "base_color" if sampler == BASE_SAMPLER and not base else "other"
            base = base or role == "base_color"
            index, fmt = self._texture(tex, "sRGB" if role == "base_color" else "Non-Color")
            if index is None:
                continue
            slots.append({"texture": index, "role": role, "uv": 1 if sampler == LIGHTMAP_SAMPLER else 0,
                          "name": sampler,
                          "source": {"sampler": sampler, "texture": f"{tex.file.key}:{tex.index}", "format": fmt,
                                     "packed": binding.get("PackedData", 0), "mip_bias": binding.get("MipMapBias", 0),
                                     "technique": str(technique)}})
        props["kz3_samplers"] = ",".join(samplers)
        if slots:
            spec["textures"] = slots
        return spec

    def _texture_stem(self, tex):
        """The texture's file name without extension: the level's name, then the core that holds the texture
        (left out for the level's own core) and the texture's index in it. Stable across runs and option order."""
        level = _slug(self.name) or "level"
        if tex.file is self.main:
            return f"kz3_{level}_{tex.index}"
        if not hasattr(self, "_core_names"):
            # Each shared core by its own name; two with the same name (in different archive folders) keep their
            # position in the shared list as well, so they never write to one file.
            names = {}
            for f in self.files[1:]:
                core = os.path.basename(f.name.replace("\\", "/"))
                names[f.key] = _slug(core[:-5] if core.lower().endswith(".core") else core) or f.key
            counts = Counter(names.values())
            self._core_names = {k: n if counts[n] == 1 else f"{n}_{k}" for k, n in names.items()}
        return f"kz3_{level}__{self._core_names[tex.file.key]}_{tex.index}"

    def _texture(self, tex, colorspace):
        key = (id(tex), colorspace)
        if key in self._texture_cache:
            return self._texture_cache[key]
        result = (None, None)
        if self.texture_dir is None:
            self.count("textures not written (no textures option)")
        elif tex.blob is None:
            raise FormatError(f"{tex.file.name}: texture {tex.index} has no payload")
        else:
            info, reason = textures.parse(tex.blob, tex.inline)
            if info is None:
                self.count(reason + " (not read)")
            else:
                pixels = textures.top_level(info, tex.blob, tex.file.stream)
                stem = self._texture_stem(tex) + ("" if colorspace == "sRGB" else "_data")
                path = os.path.join(self.texture_dir, stem + ".dds")
                try:
                    _files.write_once(path, textures.dds(info, pixels))
                except _files.Conflict as error:
                    raise FormatError(f"textures folder: {error}") from None
                self.textures.append({"name": stem, "path": path, "colorspace": colorspace})
                self.count("textures written")
                result = (len(self.textures) - 1, textures.FORMATS[info.format][2])
        self._texture_cache[key] = result
        return result
