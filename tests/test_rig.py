"""Pure-Python tests of the pose bone selection helpers in spindle/core/rig.py, against stand-ins shaped like each
Blender version's API. Run: python3 -m unittest discover -s tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spindle.core.rig import pose_bone_selected, select_pose_bone  # noqa: E402


class Strict:
    """Like a bpy struct: only the listed attributes exist, and setting any other one raises AttributeError."""
    def __init__(self, **fields):
        object.__setattr__(self, "_fields", set(fields))
        for name, value in fields.items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        if name not in self._fields:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")
        object.__setattr__(self, name, value)


def pose_bone_4x():
    """Blender 4 (seen on 4.2): PoseBone has no select; Bone (pose_bone.bone) has select, select_head, select_tail."""
    return Strict(name="b", bone=Strict(name="b", select=False, select_head=False, select_tail=False))


def pose_bone_5x():
    """Blender 5 (seen on 5.2): PoseBone has select; Bone (pose_bone.bone) has no selection properties."""
    return Strict(name="b", select=False, bone=Strict(name="b"))


class PoseSelectionTests(unittest.TestCase):
    def test_stand_ins_match_each_api(self):
        old, new = pose_bone_4x(), pose_bone_5x()
        with self.assertRaises(AttributeError):
            old.select = True  # what a direct PoseBone.select write does on Blender 4.x
        with self.assertRaises(AttributeError):
            new.bone.select = True  # and a Bone.select write on Blender 5.x

    def test_blender_4x(self):
        pose = pose_bone_4x()
        select_pose_bone(pose, True)
        self.assertIs(pose.bone.select, True)
        self.assertIs(pose_bone_selected(pose), True)
        self.assertEqual((pose.bone.select_head, pose.bone.select_tail), (False, False))
        select_pose_bone(pose, False)
        self.assertIs(pose.bone.select, False)
        self.assertIs(pose_bone_selected(pose), False)

    def test_blender_5x(self):
        pose = pose_bone_5x()
        select_pose_bone(pose, True)
        self.assertIs(pose.select, True)
        self.assertIs(pose_bone_selected(pose), True)
        select_pose_bone(pose, False)
        self.assertIs(pose.select, False)
        self.assertIs(pose_bone_selected(pose), False)

    def test_truthy_values_become_bools(self):
        for pose in (pose_bone_4x(), pose_bone_5x()):
            select_pose_bone(pose, 1)
            self.assertIs(pose_bone_selected(pose), True)
            select_pose_bone(pose, "")
            self.assertIs(pose_bone_selected(pose), False)


if __name__ == "__main__":
    unittest.main()
