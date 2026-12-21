"""Read-back checks for a built or reopened Blender scene (the read-back pattern adapted from rc-blender).

    blender -b --factory-startup --python-exit-code 1 -P spindle/core/readback.py -- FILE.blend [--packed]

verify() returns a list of problems; an empty list means every check passed. It checks:
- images: loaded with a non-zero size (and packed into the file, with packed=True);
- meshes: polygons present, material indices within the material slots, finite vertex positions;
- skinned meshes: every vertex group names a bone of the armature, weights sum to 1 (weights=True; for a mesh
  flagged spindle_skin_weights "raw", each weight is 0 to 1 instead), moving the
  strongest bone of vertex 0 deforms the skin, and restoring the bone restores it;
- animated objects (rigs, cameras, anything with an action or NLA strips): each clip (the active action and every
  NLA strip's action, with its slot) is played on its own, at every key frame and at the clip's first, middle and
  last frame, and must give finite transforms within LIMIT, finite bone poses and finite deformed vertices for
  meshes skinned to the rig. The builder leaves clips on muted NLA tracks, so the scene as saved plays none of them.
  The active action, its slot, the NLA state, every animated value and the scene frame are restored afterwards, also
  when a check raises. An object in NLA tweak mode is checked as it stands, at its tweaked clip's frames.
Run from the command line, it opens FILE.blend, prints each problem and exits 1 if there are any.
"""
import ast
import math
import sys

LIMIT = 1e5  # metres; anything farther out is treated as a broken transform


def _finite(values):
    return all(math.isfinite(v) for v in values)


def _coords(mesh):
    import array
    out = array.array("f", [0.0]) * (3 * len(mesh.vertices))
    mesh.vertices.foreach_get("co", out)
    return out


def _armature(obj):
    for modifier in obj.modifiers:
        if modifier.type == "ARMATURE" and modifier.object is not None:
            return modifier.object
    return None


def _animated(obj):
    data = obj.animation_data
    return bool(data and (data.action or any(t.strips for t in data.nla_tracks)))


def _clips(data):
    """Each (action, slot) the object can play, once each: the active action, then every NLA strip's action."""
    pairs = [(data.action, getattr(data, "action_slot", None))] if data.action else []
    pairs += [(s.action, getattr(s, "action_slot", None)) for t in data.nla_tracks for s in t.strips if s.action]
    clips, seen = [], set()
    for action, slot in pairs:
        key = (action.as_pointer(), slot.handle if slot is not None else None)
        if key not in seen:
            seen.add(key)
            clips.append((action, slot))
    return clips


def _curves(action, slot):
    """The clip's F-curves: in a slotted action (Blender 4.4+) only its slot's channel bags, else the legacy list."""
    layers = getattr(action, "layers", None)
    if layers:
        strips = [strip for layer in layers for strip in layer.strips]
        if slot is not None:
            bags = [strip.channelbag(slot) for strip in strips]
        else:
            bags = [bag for strip in strips for bag in strip.channelbags]
        return [c for bag in bags if bag is not None for c in bag.fcurves]
    return list(getattr(action, "fcurves", []))


def _label(action, slot):
    if slot is not None and len(getattr(action, "slots", ())) > 1:
        return f"{action.name} (slot {getattr(slot, 'name_display', slot.identifier)})"
    return action.name


def _sample_frames(action, curves):
    """Every key frame of the clip, plus its first, middle and last frame. Frames may be fractional."""
    start, end = action.frame_range
    frames = {start, (start + end) / 2, end}
    frames.update(k.co[0] for c in curves for k in c.keyframe_points)
    return sorted(frames)


def _set_frame(scene, frame):
    whole = math.floor(frame)
    scene.frame_set(int(whole), subframe=frame - whole)


def _target(obj, path):
    """(owner, key) for an F-curve's data path: an attribute name, or a [key] item such as a custom property."""
    if path.endswith("]"):
        head, _, key = path[:-1].rpartition("[")
        return (obj.path_resolve(head) if head else obj), ast.literal_eval(key)
    head, _, name = path.rpartition(".")
    return (obj.path_resolve(head) if head else obj), name


def _get(owner, key):
    """A copy of the value, so later changes to the property don't change it."""
    value = getattr(owner, key) if isinstance(key, str) and hasattr(owner, key) else owner[key]
    if hasattr(value, "copy"):
        return value.copy()
    if hasattr(value, "to_list"):
        return value.to_list()
    if hasattr(value, "__len__") and not isinstance(value, str):
        return tuple(value)
    return value


def _snapshot(obj, clips):
    """The current value of everything the clips animate, so playing them leaves no value behind."""
    saved = {}
    for action, slot in clips:
        for curve in _curves(action, slot):
            if curve.data_path in saved:
                continue
            try:
                owner, key = _target(obj, curve.data_path)
                saved[curve.data_path] = (owner, key, _get(owner, key))
            except (ValueError, KeyError, AttributeError, SyntaxError, TypeError):
                continue  # a path that doesn't resolve on this object animates nothing here
    return saved


def _restore_values(saved):
    for owner, key, value in saved.values():
        if isinstance(key, str) and hasattr(owner, key):
            setattr(owner, key, value)
        else:
            owner[key] = value


def _animation_state(data):
    names = ("action", "action_slot_handle", "last_slot_identifier", "use_nla", "action_blend_type",
             "action_influence", "action_extrapolation")
    return {"anim": {n: getattr(data, n) for n in names if hasattr(data, n)},
            "mute": [t.mute for t in data.nla_tracks]}


def _restore_animation(data, state):
    anim = state["anim"]
    data.action = anim["action"]
    for name, value in anim.items():
        if name != "action" and getattr(data, name) != value:
            setattr(data, name, value)
    for track, mute in zip(data.nla_tracks, state["mute"]):
        track.mute = mute


def _play(data, action, slot):
    """Make the clip the only thing the object plays: the active action at full weight, the NLA stack off."""
    data.use_nla = False
    data.action = action
    if slot is not None:
        data.action_slot = slot
    data.action_blend_type, data.action_influence, data.action_extrapolation = "REPLACE", 1.0, "HOLD"


def _check_pose(obj, skins, layer, label, frame, problems):
    """Check the object's evaluated pose at the current frame."""
    where = f"animation {obj.name}: clip {label}:"
    m = obj.matrix_world
    if not _finite([x for row in m for x in row]) or m.translation.length > LIMIT:
        problems.append(f"{where} broken transform at frame {frame:g}")
    if obj.type == "ARMATURE" and not all(_finite([x for row in p.matrix for x in row]) for p in obj.pose.bones):
        problems.append(f"{where} broken bone pose at frame {frame:g}")
    for skin in skins:
        layer.update()
        data = skin.evaluated_get(layer.depsgraph).data
        if not all(_finite(v.co) for v in data.vertices):
            problems.append(f"{where} {skin.name} deforms to non-finite points at frame {frame:g}")


def _check_clips(obj, scene, layer, problems):
    """Play each of the object's clips on its own at its sample frames, then put everything back."""
    data = obj.animation_data
    skins = [o for o in scene.objects if o.type == "MESH" and _armature(o) is obj]
    tweaking = data.use_tweak_mode
    clips = [(data.action, getattr(data, "action_slot", None))] if tweaking else _clips(data)
    state = _animation_state(data)
    saved = _snapshot(obj, clips)
    try:
        for action, slot in clips:
            label = _label(action, slot)
            if not tweaking:
                try:
                    _play(data, action, slot)
                except (RuntimeError, TypeError, ValueError) as error:
                    problems.append(f"animation {obj.name}: clip {label}: can't be played: {error}")
                    continue
            for frame in _sample_frames(action, _curves(action, slot)):
                _set_frame(scene, frame)
                _check_pose(obj, skins, layer, label, frame, problems)
    finally:
        if not tweaking:
            _restore_animation(data, state)
        _restore_values(saved)


def _evaluated_vertex(obj, layer, index):
    layer.update()
    depsgraph = layer.depsgraph
    return obj.evaluated_get(depsgraph).data.vertices[index].co.copy()


def verify(scene=None, packed=False, weights=True):
    import bpy

    scene = scene or bpy.context.scene
    layer = scene.view_layers[0]
    problems = []
    for image in bpy.data.images:
        if image.type != "IMAGE":
            continue
        if min(image.size) <= 0:
            problems.append(f"image {image.name}: not loaded or empty")
        if packed and not image.packed_file:
            problems.append(f"image {image.name}: not packed into the file")
    for mesh in bpy.data.meshes:
        if not mesh.users:
            continue
        if not mesh.polygons:
            problems.append(f"mesh {mesh.name}: no polygons")
        slots = max(len(mesh.materials), 1)
        bad = sum(1 for p in mesh.polygons if p.material_index >= slots)
        if bad:
            problems.append(f"mesh {mesh.name}: {bad} polygons use a material slot that doesn't exist")
        if not _finite(_coords(mesh)):
            problems.append(f"mesh {mesh.name}: non-finite vertex positions")
    for obj in scene.objects:
        rig = _armature(obj) if obj.type == "MESH" else None
        if rig is None:
            continue
        bones = {b.name for b in rig.data.bones}
        stray = [g.name for g in obj.vertex_groups if g.name not in bones]
        if stray:
            problems.append(f"skin {obj.name}: vertex groups without bones: {', '.join(stray[:5])}")
            continue
        if weights and obj.data.get("spindle_skin_weights") == "raw":
            # The scene asked for the source's raw weights (skin normalize false): only the range is checked.
            outside = sum(1 for v in obj.data.vertices for g in v.groups if not 0 <= g.weight <= 1)
            if outside:
                problems.append(f"skin {obj.name}: {outside} raw weights outside 0 to 1")
        elif weights:
            unnormalised = sum(1 for v in obj.data.vertices
                               if v.groups and abs(sum(g.weight for g in v.groups) - 1) > 1e-4)
            if unnormalised:
                problems.append(f"skin {obj.name}: {unnormalised} vertices with weights not summing to 1")
        if not obj.data.vertices or not obj.data.vertices[0].groups:
            continue
        group = max(obj.data.vertices[0].groups, key=lambda g: g.weight)
        bone = rig.pose.bones.get(obj.vertex_groups[group.group].name)
        if bone is None or group.weight <= 0:
            continue
        before = _evaluated_vertex(obj, layer, 0)
        original = bone.location.copy()
        bone.location.x += 0.25
        moved = _evaluated_vertex(obj, layer, 0)
        bone.location = original
        after = _evaluated_vertex(obj, layer, 0)
        if (moved - before).length <= 1e-5:
            problems.append(f"skin {obj.name}: moving bone {bone.name} doesn't deform the mesh")
        if (after - before).length > 1e-5:
            problems.append(f"skin {obj.name}: restoring bone {bone.name} doesn't restore the mesh")
    current, subframe = scene.frame_current, scene.frame_subframe
    try:
        for obj in scene.objects:
            if _animated(obj):
                _check_clips(obj, scene, layer, problems)
    finally:
        scene.frame_set(current, subframe=subframe)
    return problems


def main(argv):
    import bpy

    paths = [a for a in argv if not a.startswith("--")]
    if len(paths) != 1:
        print("readback: usage: -- FILE.blend [--packed]", file=sys.stderr)
        return 2
    bpy.ops.wm.open_mainfile(filepath=paths[0], load_ui=False)
    problems = verify(packed="--packed" in argv)
    for problem in problems:
        print("readback:", problem)
    print(f"readback: {paths[0]}: {'OK' if not problems else f'{len(problems)} problem(s)'}")
    return 1 if problems else 0


if __name__ == "__main__":
    code = main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if code:
        sys.exit(code)
