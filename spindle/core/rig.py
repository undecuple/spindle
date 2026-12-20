"""Bone collections for posing controls such as a head and a jaw (generalised from rc-blender's face controls).

organize_controls(armature, groups) puts named subtrees of a skeleton into bone collections, so an animator can
select "Jaw" or "Head" with one click (see sidebar.py). Which bones are a title's head or jaw is per-title data;
readers pass it in. Bone names are kept as the source has them.
"""


def organize_controls(armature, groups):
    """Assign bone subtrees to collections. Returns True on success, False (with no changes) otherwise.

    armature: bpy.types.Armature. groups: an ordered list of (label, root_bone_name, expected_count or None).
    Each group takes its root and all descendants, minus bones claimed by groups listed before it; so list an
    inner group (a jaw) before the group that contains it (the head). expected_count, when given, must equal the
    number of bones the group ends up with. A missing root or a count mismatch changes nothing."""
    claimed, plan = set(), []
    for label, root_name, expected in groups:
        root = armature.bones.get(root_name)
        if root is None:
            return False
        bones = [b for b in (root, *root.children_recursive) if b.name not in claimed]
        if expected is not None and len(bones) != expected:
            return False
        claimed.update(b.name for b in bones)
        plan.append((label, bones))
    for label, bones in plan:
        collection = armature.collections.get(label) or armature.collections.new(label)
        for bone in bones:
            collection.assign(bone)
    return True
