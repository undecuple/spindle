"""glTF export tuned for Godot 4.7, callable headless from a port's local build."""
import base64
import os

import bpy

# Settings chosen for Godot's glTF importer. Keys the running Blender's exporter lacks are skipped, so the same
# call works across Blender 4.2 to 5.x.
GODOT_DEFAULTS = {
    "export_format": "GLB",           # one file; Godot imports .glb directly
    "export_yup": True,               # glTF and Godot are Y-up
    "export_apply": False,            # keep armature modifiers, so skins export as skins
    "export_texcoords": True,
    "export_normals": True,
    "export_tangents": False,         # Godot generates tangents on import
    "export_materials": "EXPORT",
    "export_image_format": "AUTO",    # keep PNG as PNG and JPEG as JPEG
    "export_vertex_color": "ACTIVE",  # Blender 4.4+: write the active colour attribute as COLOR_0
    "export_cameras": False,
    "export_lights": False,
    "export_extras": True,            # custom properties become glTF extras, which Godot keeps as metadata
    "export_skins": True,
    "export_def_bones": False,
    "export_animations": True,
    "export_animation_mode": "ACTIONS",
    "export_nla_strips": True,
    "export_force_sampling": False,   # keys at their exact times: clips keep their own rates (docs/core.md)
    "export_morph": True,
    "use_active_collection": False,
    "use_selection": False,
    "use_visible": False,
    "use_renderable": False,
}


def available_options():
    return {p.identifier for p in bpy.ops.export_scene.gltf.get_rna_type().properties}


INSTANCE_COLOURS = "spindle_instance_colors"


def sidecar_path(path):
    """Where per-instance colours go for an export to path: OUT.glb -> OUT.instance-colors.bin."""
    return os.path.splitext(path)[0] + ".instance-colors.bin"


def _swap_instance_colours(objects, path, mode):
    """Replace each object's raw RGBA8 array with a reference for the export; return what to restore.

    sidecar: one file of concatenated RGBA8 runs beside the export; each node's extras give file, offset and
    length in bytes. inline: the run itself, base64-encoded, in the node's extras. Big streams belong in the
    sidecar; inline suits small scenes and tests."""
    saved, blob = {}, bytearray()
    for obj in objects:
        raw = obj.get(INSTANCE_COLOURS)
        if raw is None or isinstance(raw, (dict, str)) or hasattr(raw, "keys"):
            continue
        data = bytes(int(v) for v in raw)
        saved[obj.name] = list(raw)
        reference = {"format": "RGBA8", "space": obj.get(INSTANCE_COLOURS + "_space", "linear"),
                     "vertices": len(data) // 4}
        if mode == "inline":
            reference["data"] = base64.b64encode(data).decode("ascii")
        else:
            reference.update(file=os.path.basename(sidecar_path(path)), offset=len(blob), length=len(data))
            blob += data
        obj[INSTANCE_COLOURS] = reference
    if blob:
        with open(sidecar_path(path), "wb") as stream:
            stream.write(blob)
    return saved


def export_gltf(path, collection=None, instance_colors="sidecar", **overrides):
    """Write path as glTF with the Godot defaults plus overrides. With collection, export only that collection.

    instance_colors is "sidecar" (default) or "inline"; see _swap_instance_colours. Returns the settings
    actually passed, after dropping keys this Blender's exporter does not have."""
    if instance_colors not in ("sidecar", "inline"):
        raise ValueError('instance_colors must be "sidecar" or "inline"')
    settings = dict(GODOT_DEFAULTS, **overrides)
    if path.lower().endswith(".gltf") and "export_format" not in overrides:
        settings["export_format"] = "GLTF_SEPARATE"
    if collection is not None:
        layer = bpy.context.view_layer.layer_collection.children.get(collection.name)
        if layer is None:
            raise ValueError(f"collection {collection.name!r} is not in the view layer")
        bpy.context.view_layer.active_layer_collection = layer
        settings["use_active_collection"] = True
    known = available_options()
    passed = {k: v for k, v in settings.items() if k in known}
    objects = list(collection.all_objects) if collection is not None else list(bpy.context.scene.objects)
    saved = _swap_instance_colours(objects, path, instance_colors)
    # Blender's clock is fps / fps_base, but the glTF exporter turns frames into seconds with fps * fps_base. Give
    # it the reciprocal base for the export, so a key's glTF time is its time on Blender's clock (no change at
    # fps_base 1). tests/blender_timing.py checks this at 30 / 1.001 fps.
    render = bpy.context.scene.render
    fps_base = render.fps_base
    try:
        render.fps_base = 1.0 / fps_base
        result = bpy.ops.export_scene.gltf(filepath=path, **passed)
    finally:
        render.fps_base = fps_base
        for obj in objects:
            if obj.name in saved:
                obj[INSTANCE_COLOURS] = saved[obj.name]
    if "FINISHED" not in result:
        raise RuntimeError(f"glTF export failed: {result}")
    return passed
