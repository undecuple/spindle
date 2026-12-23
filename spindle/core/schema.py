"""The neutral scene intermediate that format readers emit and the core builds in Blender.

A scene is a JSON-compatible dict (schema "spindle/scene", version 1). Readers produce it from the
player's own files; the core never sees a game format. Indices refer to positions in the top-level lists.

    {
      "schema": "spindle/scene", "version": 1, "name": "free text",
      "units": {"up": "Z" or "Y", "scale": 1.0},        # source axis convention and metres per source unit
      "textures":  [{"name", "path", "colorspace": "sRGB" | "Non-Color"}],
      "materials": [{"name", "base_color": [r, g, b, a], "base_color_texture": tex | null,
                     "normal_texture": tex | null, "roughness": 0.5, "metallic": 0.0,
                     "alpha_mode": "OPAQUE" | "CLIP" | "BLEND", "alpha_cutoff": 0.5, "double_sided": false,
                     "alpha_compare": "GEQUAL" | "GREATER",
                     "textures": [{"texture": tex, "role": ROLE, "uv": 0, "wrap_s": WRAP, "wrap_t": WRAP,
                                   "filter": "LINEAR" | "NEAREST", "name": "slot name", "source": {raw values}}],
                     "depth_write": true,
                     "blend": {"mode": "ALPHA" | "ADD" | "MULTIPLY" | "PREMULTIPLIED" | "CUSTOM",
                               "src", "dst", "equation", "src_alpha", "dst_alpha", "equation_alpha",
                               "raw": {name: number}},
                     "properties": {...}}],
      "meshes":    [{"name", "positions": [[x, y, z]], "faces": [[i, j, k, ...]],
                     "normals": [[x, y, z]] per vertex, "uvs": [[[u, v]] per vertex] per layer,
                     "colors": [[r, g, b, a]] per vertex, "face_materials": [material] per face,
                     "skin": {"skeleton": skel, "joints": [[bone]] per vertex, "weights": [[w]] per vertex,
                              "normalize": true},
                     "color_space": "linear" | "sRGB", "color_scale": 1.0, "exact": false, "properties": {...}}],
      "skeletons": [{"name", "bones": [{"name", "parent": bone | null, "matrix": 4x4 rest matrix, "length"}]}],
      "animations":[{"name", "skeleton": skel | "object": obj, "fps": 30,
                     "tracks": [{"bone": name (skeleton animations only), "frames": [f], "location": [[x, y, z]],
                                 "rotation": [[w, x, y, z]], "scale": [[x, y, z]]}]}],
      "objects":   [{"name", "mesh": mesh | null, "skeleton": skel | null, "armature": object | null,
                     "parent": object | null, "translation": [x, y, z], "rotation": [w, x, y, z],
                     "scale": [x, y, z], "properties": {str: str | number | bool},
                     "camera": {"yfov": radians, "znear": 0.1, "zfar": 1000.0},
                     "colors": [[r, g, b, a]] per vertex of its mesh, "instance_colors": "extras" | "copy"}]
    }

Optional keys may be left out. Rules:
- uvs (u, v) have v pointing up, as in Blender and glTF; readers flip v themselves when their format stores it
  down. Texture paths are relative to the scene file unless absolute.
- Bone matrices are row-major 4x4 rest matrices in the armature's space (source axes); "length" defaults to 0.1.
- Animation tracks hold pose values in each bone's own rest frame (what Blender's pose bones and glTF store),
  so they need no axis conversion. Frames are in animation frames at "fps": a key at frame f is at f / fps seconds,
  in Blender and in the glTF. Values between keys are interpolated linearly.
- An object has at most one of "mesh" and "skeleton". An object with "skeleton" becomes an armature. A skinned
  mesh object (its mesh has "skin") must name its armature object in "armature": an earlier object whose
  skeleton is the skin's skeleton. Without one the mesh would export with no skin, so validation refuses it.
  Objects sharing a mesh index share one mesh datablock, so the glTF exporter writes the mesh once and
  instances it.

Extensions (all optional; the defaults keep the behaviour above):
- textures: a material's texture slots. ROLE is "base_color", "normal", "emission" or "metallic_roughness"
  (connected, so glTF exports them) or "occlusion" / "other" (recorded only). WRAP is "REPEAT", "CLAMP" or
  "MIRROR"; S and T may differ. Every slot, with its raw "source" values, is kept in the material's extras
  (spindle_textures) for the port. base_color_texture and normal_texture are shorthands for one slot each.
- alpha_compare: "GEQUAL" (the default) keeps alpha >= cutoff, glTF MASK's own rule; "GREATER" keeps alpha > cutoff.
  Both keep 8-bit alpha exactly: the exported cutoff is mask_cutoff() below, half a step below the first byte that
  passes, and with GREATER 1.0 no texel is kept. The requested test and cutoff are kept in extras. Blender's preview
  keeps the same texels (1 - (alpha < exported cutoff)).
- depth_write and blend: glTF has no fields for them, so they go to material extras (spindle_depth_write,
  spindle_blend) exactly as given, for the port's import step. Use blend.raw for source values.
- color_space: per-vertex colours are linear by default; "sRGB" colours are converted to linear, which is what
  glTF's COLOR_0 holds. color_scale (for example 2.0 when a shader doubles vertex colour) goes to mesh extras.
- exact: true keeps every face as given. Blender's mesh.validate(), which the build and the glTF exporter both run,
  merges repeated faces (the same vertices), and a game may draw a triangle twice on purpose. With exact, a repeated
  face gets its own copies of its vertices in Blender (appended after the source vertices, with the same values), so
  it survives, in Blender and in the glTF (which keeps the copies too). The mesh records spindle_exact_split = {"repeated_faces": [face indices], "source_vertices": [the source vertex of
  each added vertex], "first_added": source vertex count}, carried to the glTF as mesh extras, for write-back.
- skin.normalize: true (default) writes normalised weights; false keeps the raw weights (each 0 to 1) in the
  vertex groups. glTF export always normalises; the mesh's extras say the source was raw.
- properties on meshes and materials become custom properties and then glTF extras, as on objects. Use them for
  provenance (source offsets, ids) that write-back needs: they survive the build, a .blend save and export.
- camera: a perspective camera object. Its local frame is the usual camera frame (looking down -Z, +Y up) in
  both conventions, so only its placement is converted.
- colors on an object: per-instance vertex colours for its (shared) mesh. "extras" (default) keeps the mesh
  shared and exports the colours outside the mesh: as a sidecar file named in the node's extras, or inline
  (see core/export.py). "copy" gives this object its own mesh copy with the colours, so glTF writes a separate
  mesh for it. Values are 0 to 1 and are stored as RGBA8.
- animations with "object" animate that object's transform (tracks without "bone"); with a camera this is
  how cinematic camera moves are carried.

validate() checks the scene's own structure. check_textures() checks, before a build, that every texture file it
names is a regular file that can be opened for reading; the CLI runs both before it builds anything.
"""
import json
import os

ROLES = ("base_color", "normal", "emission", "metallic_roughness", "occlusion", "other")
WRAPS = ("REPEAT", "CLAMP", "MIRROR")
BLEND_MODES = ("ALPHA", "ADD", "MULTIPLY", "PREMULTIPLIED", "CUSTOM")

SCHEMA = "spindle/scene"
VERSION = 1


def mask_cutoff(compare, cutoff):
    """The glTF MASK cutoff (texels with alpha >= it are kept) for a material's alpha test, or None to keep nothing.

    Both tests are matched exactly for 8-bit alpha, where byte b is alpha b / 255. "GEQUAL" keeps alpha >= cutoff
    and "GREATER" keeps alpha > cutoff. The kept bytes are those from first, the smallest byte that passes the test
    (first / 255 >= cutoff, or > cutoff), up to 255, and the result is (first - 0.5) / 255, half a step below first.
    Byte first passes and first - 1 fails by half a step, whether alpha and the cutoff are compared in float32 (a GPU,
    Blender's float32 node value) or in double. The cutoff itself is not used even for GEQUAL: float32(k / 255) is
    slightly above k / 255 for every byte k from 1 to 254, so a reader comparing in double would drop byte k.
    When first is 0 (cutoff 0) the result is 0.0, since glTF needs alphaCutoff >= 0, and every byte passes. When no
    byte passes (GREATER 1.0, or a cutoff above 1) the result is None: no texel passes."""
    if compare == "GREATER":
        first = next((b for b in range(256) if b / 255 > cutoff), None)
    else:
        first = next((b for b in range(256) if b / 255 >= cutoff), None)
    return None if first is None else max(first - 0.5, 0.0) / 255


class SchemaError(ValueError):
    """Raised with a path such as meshes[2].faces[7] and what is wrong there."""


def _fail(path, text):
    raise SchemaError(" ".join(f"{path}: {text}".splitlines()))  # one line, whatever a name in the scene holds


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _vector(value, size, path):
    if not isinstance(value, (list, tuple)) or len(value) != size or not all(_number(x) for x in value):
        _fail(path, f"expected {size} numbers")


def _vectors(values, size, count, path):
    if not isinstance(values, list):
        _fail(path, "expected a list")
    if count is not None and len(values) != count:
        _fail(path, f"expected {count} entries (one per vertex), found {len(values)}")
    for i, value in enumerate(values):
        _vector(value, size, f"{path}[{i}]")


def _index(value, limit, path, optional=True):
    if value is None and optional:
        return
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < limit:
        _fail(path, f"expected an index below {limit}")


def _armature(obj, i, lists):
    """A skinned mesh object must name a compatible armature: an earlier object with a skeleton that has every bone
    the weights name. Without one, the build makes vertex groups but no armature modifier, and the glTF loses the
    skin. An armature on an object without a skinned mesh is refused too."""
    p = f"objects[{i}].armature"
    who = f'"{obj.get("name")}"'
    mesh = lists["meshes"][obj["mesh"]] if obj.get("mesh") is not None else None
    skin = mesh.get("skin") if mesh is not None else None
    if obj.get("armature") is None:
        if skin is not None:
            _fail(p, f"{who} has a skinned mesh (meshes[{obj['mesh']}]) but no armature; name an earlier object "
                     f"whose skeleton is skeletons[{skin['skeleton']}]")
        return
    k = obj["armature"]
    target = lists["objects"][k]
    if skin is None:
        _fail(p, f"{who} has an armature but no skinned mesh")
    if target.get("skeleton") is None:
        _fail(p, f'{who} names objects[{k}] ("{target.get("name")}"), which is not an armature (it has no skeleton)')
    if target["skeleton"] != skin["skeleton"]:
        have = {b["name"] for b in lists["skeletons"][target["skeleton"]]["bones"]}
        bones = lists["skeletons"][skin["skeleton"]]["bones"]
        used = sorted({j for joints in skin["joints"] for j in joints})
        missing = [bones[j]["name"] for j in used if bones[j]["name"] not in have]
        lack = f"; it lacks bones the weights name: {', '.join(missing)}" if missing else ""
        _fail(p, f"{who}'s armature objects[{k}] has skeletons[{target['skeleton']}], but its mesh "
                 f"(meshes[{obj['mesh']}]) is skinned to skeletons[{skin['skeleton']}]{lack}")


def _named(items, key):
    if not isinstance(items, list):
        _fail(key, "expected a list")
    for i, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            _fail(f"{key}[{i}]", "expected an object with a non-empty name")


def _matrix(value, path):
    if not isinstance(value, list) or len(value) != 4:
        _fail(path, "expected a 4x4 row-major matrix")
    for r, row in enumerate(value):
        _vector(row, 4, f"{path}[{r}]")


def _properties(props, path):
    if not isinstance(props, dict) or not all(isinstance(k, str) and (isinstance(v, (str, bool)) or _number(v))
                                              for k, v in props.items()):
        _fail(path, "expected string keys with string, number or boolean values")


def _texture_slots(mat, n_textures, path):
    slots = mat.get("textures", [])
    if not isinstance(slots, list):
        _fail(f"{path}.textures", "expected a list")
    connected = set()
    for t, slot in enumerate(slots):
        q = f"{path}.textures[{t}]"
        if not isinstance(slot, dict):
            _fail(q, "expected an object")
        _index(slot.get("texture"), n_textures, f"{q}.texture", optional=False)
        role = slot.get("role", "base_color")
        if role not in ROLES:
            _fail(f"{q}.role", f"expected one of {', '.join(ROLES)}")
        if role in ("base_color", "normal", "emission", "metallic_roughness"):
            if role in connected:
                _fail(f"{q}.role", f"only one {role} slot can be connected")
            connected.add(role)
        uv = slot.get("uv", 0)
        if not isinstance(uv, int) or isinstance(uv, bool) or not 0 <= uv < 8:
            _fail(f"{q}.uv", "expected a UV layer index from 0 to 7")
        for key in ("wrap_s", "wrap_t"):
            if slot.get(key, "REPEAT") not in WRAPS:
                _fail(f"{q}.{key}", f"expected one of {', '.join(WRAPS)}")
        if slot.get("filter", "LINEAR") not in ("LINEAR", "NEAREST"):
            _fail(f"{q}.filter", 'expected "LINEAR" or "NEAREST"')
        if "name" in slot and not isinstance(slot["name"], str):
            _fail(f"{q}.name", "expected a string")
        if "source" in slot:
            _properties(slot["source"], f"{q}.source")
    for key, role in (("base_color_texture", "base_color"), ("normal_texture", "normal")):
        if mat.get(key) is not None and role in connected:
            _fail(f"{path}.{key}", f"also given as a {role} slot in textures")


def _blend(blend, path):
    if not isinstance(blend, dict) or blend.get("mode", "ALPHA") not in BLEND_MODES:
        _fail(path, f"expected an object with mode one of {', '.join(BLEND_MODES)}")
    for key in ("src", "dst", "equation", "src_alpha", "dst_alpha", "equation_alpha"):
        if key in blend and not isinstance(blend[key], str):
            _fail(f"{path}.{key}", "expected a string")
    if blend.get("mode") == "CUSTOM" and not ("src" in blend and "dst" in blend):
        _fail(path, "CUSTOM needs src and dst")
    if "raw" in blend:
        _properties(blend["raw"], f"{path}.raw")


def load(path):
    """The JSON in a scene file, not validated yet. Raises OSError when the file can't be opened, and SchemaError when
    its text is not JSON that Python can read: cut off, not UTF-8, a number too long or lists nested too deep."""
    with open(path, encoding="utf-8") as stream:
        try:
            return json.load(stream)
        except (ValueError, RecursionError) as error:
            raise SchemaError(f"{path}: not a scene file: {error}") from None


def validate(scene):
    """Check a scene dict and return it. Raises SchemaError on the first problem."""
    if not isinstance(scene, dict):
        _fail("scene", "expected an object")
    if scene.get("schema") != SCHEMA or scene.get("version") != VERSION:
        _fail("scene", f'expected "schema": "{SCHEMA}" and "version": {VERSION}')
    units = scene.get("units", {})
    if not isinstance(units, dict) or units.get("up", "Z") not in ("Y", "Z"):
        _fail("units.up", 'expected "Y" or "Z"')
    if not _number(units.get("scale", 1.0)) or units.get("scale", 1.0) <= 0:
        _fail("units.scale", "expected a positive number")
    lists = {key: scene.get(key, []) for key in ("textures", "materials", "meshes", "skeletons", "animations", "objects")}
    for key, items in lists.items():
        _named(items, key)
    n = {key: len(items) for key, items in lists.items()}

    for i, tex in enumerate(lists["textures"]):
        if not isinstance(tex.get("path"), str) or not tex["path"]:
            _fail(f"textures[{i}].path", "expected a file path")
        if tex.get("colorspace", "sRGB") not in ("sRGB", "Non-Color"):
            _fail(f"textures[{i}].colorspace", 'expected "sRGB" or "Non-Color"')

    for i, mat in enumerate(lists["materials"]):
        p = f"materials[{i}]"
        if "base_color" in mat:
            _vector(mat["base_color"], 4, f"{p}.base_color")
        for key in ("base_color_texture", "normal_texture"):
            _index(mat.get(key), n["textures"], f"{p}.{key}")
        for key in ("roughness", "metallic", "alpha_cutoff"):
            if key in mat and (not _number(mat[key]) or not 0 <= mat[key] <= 1):
                _fail(f"{p}.{key}", "expected a number from 0 to 1")
        if mat.get("alpha_mode", "OPAQUE") not in ("OPAQUE", "CLIP", "BLEND"):
            _fail(f"{p}.alpha_mode", 'expected "OPAQUE", "CLIP" or "BLEND"')
        if mat.get("alpha_compare", "GEQUAL") not in ("GEQUAL", "GREATER"):
            _fail(f"{p}.alpha_compare", 'expected "GEQUAL" or "GREATER"')
        _texture_slots(mat, n["textures"], p)
        if "depth_write" in mat and not isinstance(mat["depth_write"], bool):
            _fail(f"{p}.depth_write", "expected true or false")
        if "blend" in mat:
            _blend(mat["blend"], f"{p}.blend")
        if "properties" in mat:
            _properties(mat["properties"], f"{p}.properties")

    bone_counts = []
    for i, skel in enumerate(lists["skeletons"]):
        p = f"skeletons[{i}]"
        bones = skel.get("bones")
        _named(bones if isinstance(bones, list) else None, f"{p}.bones")
        if not bones:
            _fail(f"{p}.bones", "expected at least one bone")
        names = set()
        for b, bone in enumerate(bones):
            q = f"{p}.bones[{b}]"
            if bone["name"] in names:
                _fail(q, f"duplicate bone name {bone['name']!r}")
            names.add(bone["name"])
            # Parents come first, so the tree has no cycles and builds in one pass.
            _index(bone.get("parent"), b, f"{q}.parent")
            _matrix(bone.get("matrix"), f"{q}.matrix")
            if "length" in bone and (not _number(bone["length"]) or bone["length"] <= 0):
                _fail(f"{q}.length", "expected a positive number")
        bone_counts.append(len(bones))

    for i, mesh in enumerate(lists["meshes"]):
        p = f"meshes[{i}]"
        _vectors(mesh.get("positions"), 3, None, f"{p}.positions")
        count = len(mesh["positions"])
        faces = mesh.get("faces")
        if not isinstance(faces, list) or not faces:
            _fail(f"{p}.faces", "expected at least one face")
        for f, face in enumerate(faces):
            if (not isinstance(face, list) or len(face) < 3
                    or not all(isinstance(v, int) and not isinstance(v, bool) and 0 <= v < count for v in face)
                    or len(set(face)) != len(face)):
                _fail(f"{p}.faces[{f}]", f"expected 3 or more distinct vertex indices below {count}")
        if "normals" in mesh:
            _vectors(mesh["normals"], 3, count, f"{p}.normals")
        if "uvs" in mesh:
            if not isinstance(mesh["uvs"], list) or len(mesh["uvs"]) > 8:
                _fail(f"{p}.uvs", "expected up to 8 layers")
            for layer, uv in enumerate(mesh["uvs"]):
                _vectors(uv, 2, count, f"{p}.uvs[{layer}]")
        if "colors" in mesh:
            _vectors(mesh["colors"], 4, count, f"{p}.colors")
        if "exact" in mesh and not isinstance(mesh["exact"], bool):
            _fail(f"{p}.exact", "expected true or false")
        if "face_materials" in mesh:
            fm = mesh["face_materials"]
            if not isinstance(fm, list) or len(fm) != len(faces):
                _fail(f"{p}.face_materials", "expected one material index per face")
            for f, m in enumerate(fm):
                _index(m, n["materials"], f"{p}.face_materials[{f}]", optional=False)
        if "skin" in mesh:
            skin = mesh["skin"]
            if not isinstance(skin, dict):
                _fail(f"{p}.skin", "expected an object")
            _index(skin.get("skeleton"), n["skeletons"], f"{p}.skin.skeleton", optional=False)
            bones = bone_counts[skin["skeleton"]]
            joints, weights = skin.get("joints"), skin.get("weights")
            if not isinstance(joints, list) or not isinstance(weights, list) or len(joints) != count or len(weights) != count:
                _fail(f"{p}.skin", "expected joints and weights lists with one entry per vertex")
            for v, (js, ws) in enumerate(zip(joints, weights)):
                if not isinstance(js, list) or not isinstance(ws, list) or len(js) != len(ws):
                    _fail(f"{p}.skin[{v}]", "joints and weights must be lists of the same length")
                for j, w in zip(js, ws):
                    _index(j, bones, f"{p}.skin.joints[{v}]", optional=False)
                    if not _number(w) or w < 0:
                        _fail(f"{p}.skin.weights[{v}]", "expected non-negative numbers")
                    if not skin.get("normalize", True) and w > 1:
                        _fail(f"{p}.skin.weights[{v}]", "raw weights (normalize false) must be 0 to 1")
            if not isinstance(skin.get("normalize", True), bool):
                _fail(f"{p}.skin.normalize", "expected true or false")
        if mesh.get("color_space", "linear") not in ("linear", "sRGB"):
            _fail(f"{p}.color_space", 'expected "linear" or "sRGB"')
        if "color_scale" in mesh and (not _number(mesh["color_scale"]) or mesh["color_scale"] <= 0):
            _fail(f"{p}.color_scale", "expected a positive number")
        if "properties" in mesh:
            _properties(mesh["properties"], f"{p}.properties")

    for i, anim in enumerate(lists["animations"]):
        p = f"animations[{i}]"
        if (anim.get("skeleton") is None) == (anim.get("object") is None):
            _fail(p, 'expected exactly one of "skeleton" and "object"')
        if anim.get("skeleton") is not None:
            _index(anim["skeleton"], n["skeletons"], f"{p}.skeleton", optional=False)
            names = {b["name"] for b in lists["skeletons"][anim["skeleton"]]["bones"]}
        else:
            _index(anim["object"], n["objects"], f"{p}.object", optional=False)
            if lists["objects"][anim["object"]].get("skeleton") is not None:
                _fail(f"{p}.object", "animate an armature's bones with a skeleton animation")
            names = None
        if not _number(anim.get("fps", 30)) or anim.get("fps", 30) <= 0:
            _fail(f"{p}.fps", "expected a positive number")
        tracks = anim.get("tracks")
        if not isinstance(tracks, list) or not tracks:
            _fail(f"{p}.tracks", "expected at least one track")
        if names is None and len(tracks) != 1:
            _fail(f"{p}.tracks", "an object animation has exactly one track")
        for t, track in enumerate(tracks):
            q = f"{p}.tracks[{t}]"
            if not isinstance(track, dict):
                _fail(q, "expected an object")
            if names is not None and (not isinstance(track.get("bone"), str) or track["bone"] not in names):
                _fail(f"{q}.bone", "expected the name of a bone in the animation's skeleton")
            if names is None and "bone" in track:
                _fail(f"{q}.bone", "object animation tracks have no bone")
            frames = track.get("frames")
            if not isinstance(frames, list) or not frames or not all(_number(f) for f in frames):
                _fail(f"{q}.frames", "expected a non-empty list of frame numbers")
            if any(b <= a for a, b in zip(frames, frames[1:])):
                _fail(f"{q}.frames", "expected strictly increasing frames")
            channels = [k for k in ("location", "rotation", "scale") if k in track]
            if not channels:
                _fail(q, "expected at least one of location, rotation, scale")
            for key in channels:
                _vectors(track[key], 4 if key == "rotation" else 3, len(frames), f"{q}.{key}")

    for i, obj in enumerate(lists["objects"]):
        p = f"objects[{i}]"
        kinds = [k for k in ("mesh", "skeleton", "camera") if obj.get(k) is not None]
        if len(kinds) > 1:
            _fail(p, f"an object has at most one of mesh, skeleton and camera (found {', '.join(kinds)})")
        if obj.get("camera") is not None:
            cam = obj["camera"]
            if not isinstance(cam, dict) or not _number(cam.get("yfov")) or not 0 < cam["yfov"] < 3.14159:
                _fail(f"{p}.camera.yfov", "expected a vertical field of view in radians, between 0 and pi")
            near, far = cam.get("znear", 0.1), cam.get("zfar", 1000.0)
            if not _number(near) or not _number(far) or not 0 < near < far:
                _fail(f"{p}.camera", "expected 0 < znear < zfar")
        if "colors" in obj:
            if obj.get("mesh") is None:
                _fail(f"{p}.colors", "per-instance colours need a mesh")
            _vectors(obj["colors"], 4, len(lists["meshes"][obj["mesh"]]["positions"]) if
                     isinstance(obj["mesh"], int) and 0 <= obj["mesh"] < n["meshes"] else None, f"{p}.colors")
            if any(not 0 <= c <= 1 for colour in obj["colors"] for c in colour):
                _fail(f"{p}.colors", "expected values from 0 to 1")
        if obj.get("instance_colors", "extras") not in ("extras", "copy"):
            _fail(f"{p}.instance_colors", 'expected "extras" or "copy"')
        _index(obj.get("mesh"), n["meshes"], f"{p}.mesh")
        _index(obj.get("skeleton"), n["skeletons"], f"{p}.skeleton")
        # Parents and armatures come first, so objects build in order.
        _index(obj.get("parent"), i, f"{p}.parent")
        _index(obj.get("armature"), i, f"{p}.armature")
        _armature(obj, i, lists)
        for key, size in (("translation", 3), ("rotation", 4), ("scale", 3)):
            if key in obj:
                _vector(obj[key], size, f"{p}.{key}")
        _properties(obj.get("properties", {}), f"{p}.properties")
    return scene


def texture_path(tex, folder):
    """A texture's file: its path as given when absolute, otherwise relative to folder (the scene file's folder)."""
    return tex["path"] if os.path.isabs(tex["path"]) else os.path.join(folder, tex["path"])


def _texture_users(scene, index):
    """Where a validated scene uses texture `index`: material shorthands and slots, as schema paths with names."""
    users = []
    for m, mat in enumerate(scene.get("materials", [])):
        p = f'materials[{m}] "{mat["name"]}"'
        for key in ("base_color_texture", "normal_texture"):
            if mat.get(key) == index:
                users.append(f"{p} {key}")
        for t, slot in enumerate(mat.get("textures", [])):
            if slot["texture"] == index:
                name = f' "{slot["name"]}"' if "name" in slot else ""
                users.append(f'{p} textures[{t}]{name} ({slot.get("role", "base_color")})')
    return users


def check_textures(scene, folder):
    """Check that every texture file a validated scene names exists, is a regular file and can be opened for
    reading, before anything is built. Raises SchemaError naming the texture, its resolved file and the material
    slots that use it. Only the file is checked, not its contents: an image Blender cannot decode is left to the
    build. Returns the scene."""
    for i, tex in enumerate(scene.get("textures", [])):
        path = os.path.abspath(texture_path(tex, folder))
        if not os.path.exists(path):  # a broken link too
            problem = "no such file"
        elif os.path.isdir(path):
            problem = "is a folder, not a file"
        elif not os.path.isfile(path):
            problem = "is not a regular file"  # a FIFO or device: opening it could block or never end
        else:
            try:
                with open(path, "rb"):
                    problem = None
            except OSError as error:
                problem = f"can't be read ({error.strerror or error})"
        if problem:
            users = _texture_users(scene, i)
            more = f" and {len(users) - 3} more" if len(users) > 3 else ""
            used = f"used by {', '.join(users[:3])}{more}" if users else "used by no material"
            _fail(f'textures[{i}] "{tex["name"]}"', f"{path}: {problem}; {used}")
    return scene
