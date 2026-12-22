"""Build a neutral scene (core/schema.py) in Blender: textures, materials, meshes, skins, skeletons, animations
and placed, instanced objects. Needs bpy; everything is created inside one new collection."""
import os

import bpy
from mathutils import Matrix, Quaternion, Vector

from .schema import mask_cutoff, texture_path, validate

# Source Y-up to Blender Z-up: (x, y, z) -> (x, -z, y).
Y_UP = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))


class Space:
    """Axis and unit conversion from the source convention to Blender's."""

    def __init__(self, units):
        self.scale = float(units.get("scale", 1.0))
        self.axes = Y_UP if units.get("up", "Z") == "Y" else Matrix.Identity(4)
        self.axes3 = self.axes.to_3x3()

    def point(self, p):
        return self.axes3 @ Vector(p) * self.scale

    def direction(self, d):
        return (self.axes3 @ Vector(d)).normalized()

    def object_matrix(self, translation, rotation, scale):
        local = Matrix.LocRotScale(Vector(translation) * self.scale, Quaternion(rotation), Vector(scale))
        return self.axes @ local @ self.axes.inverted()

    def camera_matrix(self, translation, rotation, scale):
        # A camera's own frame (looking down -Z, +Y up) is the same in both conventions: convert placement only.
        local = Matrix.LocRotScale(Vector(translation) * self.scale, Quaternion(rotation), Vector(scale))
        return self.axes @ local

    def bone_matrix(self, rows):
        m = Matrix(rows)
        m.translation = m.translation * self.scale
        # The bone's own frame stays as it is, so pose values from the source need no conversion.
        return self.axes @ m


def _file_key(path):
    return os.path.normcase(os.path.realpath(path))


def _textures(scene, folder):
    """One image per texture. An image already in the file is reused only when it is the same file (resolved path)
    in the same colour space, and a reused image keeps its name and settings: one file used as an sRGB colour and as
    Non-Color data gets two images, and a later import never changes an image that earlier materials use.
    A file Blender can't open here (gone or unreadable since schema.check_textures passed) raises OSError naming it,
    so callers report it in one line as a build failure."""
    known = {}
    for image in bpy.data.images:
        if image.source == "FILE" and image.filepath:
            path = _file_key(bpy.path.abspath(image.filepath, library=image.library))
            known.setdefault((path, image.colorspace_settings.name), image)
    images = []
    for tex in scene.get("textures", []):
        path = texture_path(tex, folder)
        key = (_file_key(path), tex.get("colorspace", "sRGB"))
        image = known.get(key)
        if image is None:
            try:
                image = bpy.data.images.load(path, check_existing=False)
            except RuntimeError as error:  # Blender's "Error: Cannot read file ..."
                raise OSError(f'texture "{tex["name"]}": {os.path.abspath(path)}: {error}') from error
            image.name = tex["name"]
            image.colorspace_settings.name = key[1]
            known[key] = image
        images.append(image)
    return images


WRAP_EXTENSION = {"REPEAT": "REPEAT", "CLAMP": "EXTEND", "MIRROR": "MIRROR"}


def uv_name(layer):
    return "UVMap" if layer == 0 else f"UVMap.{layer:03d}"


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _slots(spec):
    """The material's texture slots, with the two shorthand fields turned into slots."""
    slots = [dict(s) for s in spec.get("textures", [])]
    if spec.get("base_color_texture") is not None:
        slots.insert(0, {"texture": spec["base_color_texture"], "role": "base_color"})
    if spec.get("normal_texture") is not None:
        slots.append({"texture": spec["normal_texture"], "role": "normal"})
    return slots


def _image_node(nodes, links, image, slot, x, y):
    """An image texture node with the slot's UV layer, filter and per-axis wrap.

    Equal wraps use the node's extension. Different wraps use the pattern the glTF exporter recognises: the
    node set to Extend, fed by Separate XYZ -> Math Wrap(0, 1) for REPEAT or Ping-Pong(1) for MIRROR, or nothing
    for CLAMP -> Combine XYZ."""
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.location = (x, y)
    tex.interpolation = "Closest" if slot.get("filter", "LINEAR") == "NEAREST" else "Linear"
    if slot.get("name"):
        tex.label = slot["name"]
    wrap_s, wrap_t = slot.get("wrap_s", "REPEAT"), slot.get("wrap_t", "REPEAT")
    layer = slot.get("uv", 0)
    source = None
    if layer or wrap_s != wrap_t:
        uv = nodes.new("ShaderNodeUVMap")
        uv.uv_map = uv_name(layer)
        uv.location = (x - 700, y)
        source = uv.outputs["UV"]
    if wrap_s == wrap_t:
        tex.extension = WRAP_EXTENSION[wrap_s]
        if source is not None:
            links.new(source, tex.inputs["Vector"])
        return tex
    tex.extension = "EXTEND"
    split = nodes.new("ShaderNodeSeparateXYZ")
    split.location = (x - 520, y)
    join = nodes.new("ShaderNodeCombineXYZ")
    join.location = (x - 180, y)
    links.new(source, split.inputs[0])
    for axis, wrap in ((0, wrap_s), (1, wrap_t)):
        value = split.outputs[axis]
        if wrap == "REPEAT":
            math = nodes.new("ShaderNodeMath")
            math.operation = "WRAP"
            # The exporter (and its importer) expect inputs 1 and 2 to be 0 and 1; both orders wrap into 0-1.
            math.inputs[1].default_value = 0.0
            math.inputs[2].default_value = 1.0
        elif wrap == "MIRROR":
            math = nodes.new("ShaderNodeMath")
            math.operation = "PINGPONG"
            math.inputs[1].default_value = 1.0
        else:
            math = None
        if math is not None:
            math.location = (x - 350, y - 120 * axis)
            links.new(value, math.inputs[0])
            value = math.outputs[0]
        links.new(value, join.inputs[axis])
    links.new(split.outputs[2], join.inputs[2])
    links.new(join.outputs[0], tex.inputs["Vector"])
    return tex


def _materials(scene, images):
    result = []
    textures = scene.get("textures", [])
    for spec in scene.get("materials", []):
        mat = bpy.data.materials.new(spec["name"])
        if not mat.node_tree:
            mat.use_nodes = True
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            nodes.clear()
            bsdf = nodes.new("ShaderNodeBsdfPrincipled")
            output = nodes.new("ShaderNodeOutputMaterial")
            output.location = (300, 0)
            links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
        bsdf.inputs["Base Color"].default_value = spec.get("base_color", [0.8, 0.8, 0.8, 1.0])
        bsdf.inputs["Alpha"].default_value = spec.get("base_color", [0, 0, 0, 1.0])[3]
        bsdf.inputs["Roughness"].default_value = spec.get("roughness", 0.5)
        bsdf.inputs["Metallic"].default_value = spec.get("metallic", 0.0)
        mode = spec.get("alpha_mode", "OPAQUE")
        recorded = []
        for k, slot in enumerate(_slots(spec)):
            role = slot.get("role", "base_color")
            tex = _image_node(nodes, links, images[slot["texture"]], slot, -500, 300 - 320 * k)
            if role == "base_color":
                links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
                if mode != "OPAQUE":
                    links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
            elif role == "normal":
                normal = nodes.new("ShaderNodeNormalMap")
                normal.location = (-200, 300 - 320 * k)
                if slot.get("uv", 0):
                    normal.uv_map = uv_name(slot["uv"])
                links.new(tex.outputs["Color"], normal.inputs["Color"])
                links.new(normal.outputs["Normal"], bsdf.inputs["Normal"])
            elif role == "emission":
                links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
                bsdf.inputs["Emission Strength"].default_value = 1.0
            elif role == "metallic_roughness":
                split = nodes.new("ShaderNodeSeparateColor")
                split.location = (-200, 300 - 320 * k)
                links.new(tex.outputs["Color"], split.inputs["Color"])
                links.new(split.outputs["Green"], bsdf.inputs["Roughness"])
                links.new(split.outputs["Blue"], bsdf.inputs["Metallic"])
            # occlusion and other slots stay unconnected; their records below carry them to the port.
            record = {"texture": textures[slot["texture"]]["name"], "role": role, "uv": slot.get("uv", 0),
                      "wrap_s": slot.get("wrap_s", "REPEAT"), "wrap_t": slot.get("wrap_t", "REPEAT"),
                      "filter": slot.get("filter", "LINEAR")}
            for key in ("name", "source"):
                if key in slot:
                    record[key] = slot[key]
            recorded.append(record)
        if recorded:
            mat["spindle_textures"] = recorded
        # Blender 4.2+ has no "clip" blend method. The preview is 1 - (alpha < limit), which keeps alpha >= limit
        # exactly as glTF MASK does, and which the glTF exporter recognises as alphaMode MASK with that cutoff. (A
        # "Greater Than" node would also export as MASK, but its preview hides texels at exactly the limit.) The
        # limit is mask_cutoff (schema.py) for both GEQUAL and GREATER: half a step below the first 8-bit alpha that
        # passes the material's test, so the preview, a float32 reader and a double reader keep the same bytes. When
        # no byte passes (GREATER 1.0) the alpha is a constant 0: the preview shows nothing, and the exporter writes
        # MASK with base colour alpha 0, which every glTF reader drops.
        if mode == "CLIP":
            compare = spec.get("alpha_compare", "GEQUAL")
            cutoff = spec.get("alpha_cutoff", 0.5)
            effective = mask_cutoff(compare, cutoff)
            mat["spindle_alpha"] = {"compare": compare, "cutoff": cutoff}
            if effective is None:
                for link in list(bsdf.inputs["Alpha"].links):
                    links.remove(link)
                bsdf.inputs["Alpha"].default_value = 0.0
            else:
                below = nodes.new("ShaderNodeMath")
                below.operation = "LESS_THAN"
                below.inputs[1].default_value = effective
                below.location = (-300, 0)
                keep = nodes.new("ShaderNodeMath")
                keep.operation = "SUBTRACT"
                keep.inputs[0].default_value = 1.0
                keep.location = (-150, 0)
                alpha_link = bsdf.inputs["Alpha"].links
                if alpha_link:
                    links.new(alpha_link[0].from_socket, below.inputs[0])
                else:
                    below.inputs[0].default_value = bsdf.inputs["Alpha"].default_value
                links.new(below.outputs[0], keep.inputs[1])
                links.new(keep.outputs[0], bsdf.inputs["Alpha"])
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED" if mode == "BLEND" else "DITHERED"
        mat.use_backface_culling = not spec.get("double_sided", False)
        mat["spindle_alpha_mode"] = mode
        if "depth_write" in spec:
            mat["spindle_depth_write"] = spec["depth_write"]
        if "blend" in spec:
            mat["spindle_blend"] = spec["blend"]
        for key, value in spec.get("properties", {}).items():
            mat[key] = value
        result.append(mat)
    return result


def _colour_layer(mesh, colours, space_name):
    convert = space_name == "sRGB"
    layer = mesh.color_attributes.get("Color") or mesh.color_attributes.new("Color", "FLOAT_COLOR", "POINT")
    for i, c in enumerate(colours):
        layer.data[i].color = [srgb_to_linear(x) for x in c[:3]] + [c[3]] if convert else c
    mesh.color_attributes.active_color = layer
    return layer


PER_VERTEX = ("positions", "normals", "colors")


def _exact(spec):
    """A source-exact mesh with every face kept: a face that repeats an earlier face's vertices (a game may draw a
    triangle twice, for example once per batch) gets its own copies of those vertices, so neither Blender's
    mesh.validate() nor the glTF exporter (which validates the mesh too) merges it; the glTF keeps the copies as well.
    Returns the spec to build from, with the split recorded under "_split"."""
    if not spec.get("exact", False):
        return spec
    seen, repeated, added = set(), [], []
    faces = []
    count = len(spec["positions"])
    for index, face in enumerate(spec["faces"]):
        key = tuple(sorted(face))
        if key in seen:
            repeated.append(index)
            face = list(range(count + len(added), count + len(added) + len(face)))
            added.extend(spec["faces"][index])
        seen.add(key)
        faces.append(list(face))
    out = dict(spec, faces=faces)
    out["_split"] = {"repeated_faces": repeated, "source_vertices": added, "first_added": count}
    if not added:
        return out
    for key in PER_VERTEX:
        if key in spec:
            out[key] = list(spec[key]) + [spec[key][v] for v in added]
    if "uvs" in spec:
        out["uvs"] = [list(layer) + [layer[v] for v in added] for layer in spec["uvs"]]
    if "skin" in spec:
        skin = spec["skin"]
        out["skin"] = dict(skin, joints=list(skin["joints"]) + [skin["joints"][v] for v in added],
                           weights=list(skin["weights"]) + [skin["weights"][v] for v in added])
    return out


def _mesh(spec, space, materials, skeletons):
    mesh = bpy.data.meshes.new(spec["name"])
    mesh.from_pydata([space.point(p) for p in spec["positions"]], [], [list(f) for f in spec["faces"]])
    used = sorted(set(spec.get("face_materials", [])))
    for index in used:
        mesh.materials.append(materials[index])
    if used:
        slot = {m: i for i, m in enumerate(used)}
        mesh.polygons.foreach_set("material_index", [slot[m] for m in spec["face_materials"]])
    for layer, uvs in enumerate(spec.get("uvs", [])):
        uv = mesh.uv_layers.new(name=uv_name(layer))
        for loop in mesh.loops:
            uv.data[loop.index].uv = uvs[loop.vertex_index]
    if "colors" in spec:
        _colour_layer(mesh, spec["colors"], spec.get("color_space", "linear"))
    if "color_scale" in spec:
        mesh["spindle_color_scale"] = spec["color_scale"]
    if "skin" in spec and not spec["skin"].get("normalize", True):
        mesh["spindle_skin_weights"] = "raw"
    for key, value in spec.get("properties", {}).items():
        mesh[key] = value
    if "_split" in spec:
        mesh["spindle_exact"] = True
        mesh["spindle_exact_split"] = spec["_split"]
    mesh.update()
    if spec.get("exact", False):
        # Source-exact: keep every face as given (validate would merge repeated faces, which a game may draw on
        # purpose, for example once per batch). Record what validate would have removed instead.
        probe = mesh.copy()
        probe.validate(clean_customdata=False)
        removed = len(mesh.polygons) - len(probe.polygons)
        bpy.data.meshes.remove(probe)
        seen, repeated = set(), []
        for index, face in enumerate(spec["faces"]):
            key = tuple(sorted(face))
            if key in seen:
                repeated.append(index)
            seen.add(key)
        mesh["spindle_exact"] = True
        mesh["spindle_validate_removed"] = {"faces": removed, "repeated_faces": repeated}
    else:
        mesh.validate(clean_customdata=False)
    if "normals" in spec:
        mesh.normals_split_custom_set_from_vertices([space.direction(n) for n in spec["normals"]])
    return mesh


def _skin(obj, spec, skeleton):
    names = [b["name"] for b in skeleton["bones"]]
    groups = [obj.vertex_groups.new(name=n) for n in names]
    normalize = spec["skin"].get("normalize", True)
    for v, (joints, weights) in enumerate(zip(spec["skin"]["joints"], spec["skin"]["weights"])):
        total = sum(weights)
        for j, w in zip(joints, weights):
            if w > 0:
                groups[j].add([v], (w / total if total else 0.0) if normalize else w, "REPLACE")


def _armature(name, skeleton, space, collection):
    data = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    view = bpy.context.view_layer
    view.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bones = []
    for spec in skeleton["bones"]:
        bone = data.edit_bones.new(spec["name"])
        bone.head = (0, 0, 0)
        bone.tail = (0, spec.get("length", 0.1) * space.scale, 0)
        bone.matrix = space.bone_matrix(spec["matrix"])
        if spec.get("parent") is not None:
            bone.parent = bones[spec["parent"]]
        bones.append(bone)
    bpy.ops.object.mode_set(mode="OBJECT")
    return obj


def _stash(data, actions):
    """Put each action on its own muted NLA track, which the glTF exporter writes as one animation."""
    data.action = None
    for action in actions:
        track = data.nla_tracks.new()
        track.name = action.name
        track.strips.new(action.name, int(action.frame_range[0]), action)
        track.mute = True


def _clock():
    """Blender's playback rate in frames per second: fps / fps_base (30 / 1.001 is NTSC's 29.97)."""
    render = bpy.context.scene.render
    return render.fps / render.fps_base


def _timing(anim):
    """Map a clip's source frame to a Blender frame through seconds: source frames run at the clip's own "fps", and
    the scene runs at Blender's clock, so a clip of 30 frames at 30 fps lasts one second whatever the scene's rate.
    The frame may be fractional; the glTF export keeps keys at their exact times (export.py)."""
    ratio = _clock() / anim.get("fps", 30)
    return lambda frame: frame * ratio


def _fcurves(action):
    """Every F-curve of an action: the slotted layout's channel bags (Blender 4.4+), else the legacy list."""
    layers = getattr(action, "layers", None)
    if layers:
        return [c for layer in layers for strip in layer.strips for bag in strip.channelbags for c in bag.fcurves]
    return list(getattr(action, "fcurves", []))


REST = (("location", (0, 0, 0)), ("rotation_quaternion", (1, 0, 0, 0)), ("scale", (1, 1, 1)))
TRACK_PATHS = (("location", "location"), ("rotation_quaternion", "rotation"), ("scale", "scale"))


def _finish_action(data, anim, rest_keys=()):
    """Name the action and make its keys linear: source keys are samples, and glTF LINEAR keeps them exactly.

    rest_keys are (pose bone, path) pairs the clip doesn't key: they get rest keys at the clip's first and last
    frame, so every clip poses the whole skeleton in Godot, as a sampled export did."""
    action = data.action
    action.name = anim["name"]
    action.use_fake_user = True
    action["spindle_fps"] = anim.get("fps", 30)
    if rest_keys:
        first, last = action.frame_range
        for pose, path in rest_keys:
            setattr(pose, path, dict(REST)[path])
            for frame in sorted({first, last}):
                pose.keyframe_insert(path, frame=frame)
    for curve in _fcurves(action):
        for key in curve.keyframe_points:
            key.interpolation = "LINEAR"
    return action


def _animate(armature, animation, space):
    data = armature.animation_data or armature.animation_data_create()
    stashed = []
    for anim in animation:
        data.action = None
        frame_of = _timing(anim)
        keyed = set()
        for track in anim["tracks"]:
            pose = armature.pose.bones[track["bone"]]
            pose.rotation_mode = "QUATERNION"
            for k, frame in enumerate(track["frames"]):
                if "location" in track:
                    pose.location = Vector(track["location"][k]) * space.scale
                    pose.keyframe_insert("location", frame=frame_of(frame))
                if "rotation" in track:
                    pose.rotation_quaternion = track["rotation"][k]
                    pose.keyframe_insert("rotation_quaternion", frame=frame_of(frame))
                if "scale" in track:
                    pose.scale = track["scale"][k]
                    pose.keyframe_insert("scale", frame=frame_of(frame))
            keyed |= {(pose.name, path) for path, key in TRACK_PATHS if key in track}
        rest = [(pose, path) for pose in armature.pose.bones for path, _ in REST if (pose.name, path) not in keyed]
        stashed.append(_finish_action(data, anim, rest))
    _stash(data, stashed)
    for pose in armature.pose.bones:
        pose.location, pose.rotation_quaternion, pose.scale = (0, 0, 0), (1, 0, 0, 0), (1, 1, 1)
    return stashed


def _animate_object(obj, spec, animation, space):
    """Key an object's whole transform per frame, converting each key like the object's own placement."""
    data = obj.animation_data or obj.animation_data_create()
    rest = obj.matrix_basis.copy()
    convert = space.camera_matrix if spec.get("camera") is not None else space.object_matrix
    obj.rotation_mode = "QUATERNION"
    stashed = []
    for anim in animation:
        data.action = None
        frame_of = _timing(anim)
        track = anim["tracks"][0]
        previous = None
        for k, frame in enumerate(track["frames"]):
            matrix = convert(track["location"][k] if "location" in track else spec.get("translation", (0, 0, 0)),
                             track["rotation"][k] if "rotation" in track else spec.get("rotation", (1, 0, 0, 0)),
                             track["scale"][k] if "scale" in track else spec.get("scale", (1, 1, 1)))
            location, rotation, scale = matrix.decompose()
            if previous is not None:
                rotation.make_compatible(previous)
            previous = rotation
            obj.location, obj.rotation_quaternion, obj.scale = location, rotation, scale
            for path in ("location", "rotation_quaternion", "scale"):
                obj.keyframe_insert(path, frame=frame_of(frame))
        stashed.append(_finish_action(data, anim))
    _stash(data, stashed)
    obj.matrix_basis = rest
    return stashed


def _instance_colours(obj, spec, mesh_spec):
    """Per-instance colours: kept beside the shared mesh (extras), or baked into a mesh copy (copy)."""
    colours = spec["colors"]
    space_name = mesh_spec.get("color_space", "linear")
    if spec.get("instance_colors", "extras") == "copy":
        obj.data = obj.data.copy()
        obj.data.name = f"{mesh_spec['name']}.{spec['name']}"
        added = mesh_spec.get("_split", {}).get("source_vertices", [])
        _colour_layer(obj.data, list(colours) + [colours[v] for v in added], space_name)
        return
    obj["spindle_instance_colors"] = [max(0, min(255, round(c * 255))) for colour in colours for c in colour]
    obj["spindle_instance_colors_space"] = space_name


def build(scene, folder=".", collection_name=None):
    """Build the scene in a new collection and return it. folder resolves relative texture paths."""
    validate(scene)
    space = Space(scene.get("units", {}))
    collection = bpy.data.collections.new(collection_name or scene.get("name") or "spindle scene")
    bpy.context.scene.collection.children.link(collection)
    images = _textures(scene, folder)
    materials = _materials(scene, images)
    skeletons = scene.get("skeletons", [])
    mesh_specs = [_exact(m) for m in scene.get("meshes", [])]
    meshes = [_mesh(m, space, materials, skeletons) for m in mesh_specs]
    objects = []
    for spec in scene.get("objects", []):
        if spec.get("skeleton") is not None:
            obj = _armature(spec["name"], skeletons[spec["skeleton"]], space, collection)
            anims = [a for a in scene.get("animations", []) if a.get("skeleton") == spec["skeleton"]]
            if anims:
                _animate(obj, anims, space)
        elif spec.get("camera") is not None:
            cam = spec["camera"]
            data = bpy.data.cameras.new(spec["name"])
            data.type = "PERSP"
            data.sensor_fit = "VERTICAL"
            data.angle_y = cam["yfov"]
            data.clip_start = cam.get("znear", 0.1) * space.scale
            data.clip_end = cam.get("zfar", 1000.0) * space.scale
            obj = bpy.data.objects.new(spec["name"], data)
            collection.objects.link(obj)
        else:
            data = meshes[spec["mesh"]] if spec.get("mesh") is not None else None
            obj = bpy.data.objects.new(spec["name"], data)
            collection.objects.link(obj)
            if data is not None and "skin" in mesh_specs[spec["mesh"]]:
                _skin(obj, mesh_specs[spec["mesh"]], skeletons[mesh_specs[spec["mesh"]]["skin"]["skeleton"]])
        convert = space.camera_matrix if spec.get("camera") is not None else space.object_matrix
        local = convert(spec.get("translation", (0, 0, 0)), spec.get("rotation", (1, 0, 0, 0)),
                        spec.get("scale", (1, 1, 1)))
        if spec.get("parent") is not None:
            obj.parent = objects[spec["parent"]]
        obj.matrix_basis = local
        if spec.get("armature") is not None:
            modifier = obj.modifiers.new("Armature", "ARMATURE")
            modifier.object = objects[spec["armature"]]
            if spec.get("parent") is None:
                obj.parent = objects[spec["armature"]]
        for key, value in spec.get("properties", {}).items():
            obj[key] = value
        if "colors" in spec:
            _instance_colours(obj, spec, mesh_specs[spec["mesh"]])
        objects.append(obj)
    for index, spec in enumerate(scene.get("objects", [])):
        anims = [a for a in scene.get("animations", []) if a.get("object") == index]
        if anims:
            _animate_object(objects[index], spec, anims, space)
    # Settle world matrices, so callers can read matrix_world straight away.
    bpy.context.view_layer.update()
    return collection
