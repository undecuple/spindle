"""Read-back checks for a built or reopened Blender scene (the read-back pattern adapted from rc-blender).

    blender -b --factory-startup --python-exit-code 1 -P spindle/core/readback.py -- FILE.blend [--packed]

verify() returns a list of problems; an empty list means every check passed. It checks:
- images: loaded with a non-zero size (and packed into the file, with packed=True);
- meshes: polygons present, material indices within the material slots, finite vertex positions;
- skinned meshes: every vertex group names a bone of the armature, weights sum to 1 (weights=True; for a mesh
  flagged spindle_skin_weights "raw", each weight is 0 to 1 instead), moving the
  strongest bone of vertex 0 deforms the skin, and restoring the bone restores it;
- animated objects (rigs, cameras, anything with an action or NLA strips): finite transforms at the first,
  middle and last frame, and finite deformed vertices for meshes skinned to an animated rig.
Run from the command line, it opens FILE.blend, prints each problem and exits 1 if there are any.
"""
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


def _frame_range(obj, scene):
    data = obj.animation_data
    actions = [data.action] if data.action else []
    actions += [s.action for t in data.nla_tracks for s in t.strips if s.action]
    if not actions:
        return scene.frame_start, scene.frame_end
    return (int(min(a.frame_range[0] for a in actions)), int(max(a.frame_range[1] for a in actions)))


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
    current = scene.frame_current
    for obj in scene.objects:
        if not _animated(obj):
            continue
        start, end = _frame_range(obj, scene)
        skins = [o for o in scene.objects if o.type == "MESH" and _armature(o) is obj]
        for frame in sorted({start, (start + end) // 2, end}):
            scene.frame_set(frame)
            m = obj.matrix_world
            if not _finite([x for row in m for x in row]) or m.translation.length > LIMIT:
                problems.append(f"animation {obj.name}: broken transform at frame {frame}")
            if obj.type == "ARMATURE" and not all(_finite([x for row in p.matrix for x in row]) for p in obj.pose.bones):
                problems.append(f"animation {obj.name}: broken bone pose at frame {frame}")
            for skin in skins:
                layer.update()
                data = skin.evaluated_get(layer.depsgraph).data
                if not all(_finite(v.co) for v in data.vertices):
                    problems.append(f"animation {obj.name}: {skin.name} deforms to non-finite points at frame {frame}")
    scene.frame_set(current)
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
