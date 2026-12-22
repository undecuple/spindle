"""The two-joint skin check (tests/skin_check.py) without Blender or Godot: the scalar reference against values
worked out by hand, a glTF written straight from the reference passing every stage, each control rejected by its
own guard before anything is posed, and Godot's view of the skin (as tests/godot_check.gd reports it) with its
16-bit weights. Standard library only."""
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import skin_check as sc  # noqa: E402
from spindle.core import schema  # noqa: E402


def close(a, b, tol=1e-9):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


class Reference(unittest.TestCase):
    """The scalar reference against numbers worked out by hand."""

    def test_the_scene_is_a_valid_neutral_scene(self):
        schema.validate(sc.scene())

    def test_the_bind_pose_is_the_rest_mesh(self):
        for got, (want, _) in zip(sc.reference_positions("bind"), sc.VERTICES):
            self.assertTrue(close(got, want), (got, want))

    def test_the_lower_joint_rests_turned_90_degrees_about_z(self):
        q = sc.BONES[1]["rest"][0]
        self.assertTrue(close(sc.q_rotate(q, (1, 0, 0)), (0, 1, 0)))
        self.assertTrue(close(sc.rt_matrix(sc.BONES[1]["rest"])[0][:3], (0, -1, 0)))

    def test_an_upper_vertex_at_the_end_pose_by_hand(self):
        # (0.9, 0.6, -0.35) is (-0.1, 0.1, -0.1) from the upper joint at (1, 0.5, -0.25); 60 degrees about X:
        # y' = 0.1 cos 60 + 0.1 sin 60, z' = 0.1 sin 60 - 0.1 cos 60.
        c, s = 0.5, math.sqrt(3) / 2
        want = (0.9, 0.5 + 0.1 * c + 0.1 * s, -0.25 + 0.1 * s - 0.1 * c)
        self.assertTrue(close(sc.reference_positions("end")[0], want), sc.reference_positions("end")[0])

    def test_a_lower_vertex_at_the_end_pose_by_hand(self):
        # The lower joint turns a further 90 degrees about its own Z (Z in the armature too, as the upper joint turns
        # about X only after it): first about the lower joint at (1, 1.5, -0.25): (0.5, 1.6, -0.35) is
        # (-0.5, 0.1, -0.1) from it and becomes (-0.1, -0.5, -0.1); then 60 degrees about X about the upper joint
        # at (1, 0.5, -0.25): the lower joint is (0, 1, 0) from it, the vertex (-0.1, 0.5, -0.1).
        c, s = 0.5, math.sqrt(3) / 2
        y, z = 0.5, -0.1
        want = (0.9, 0.5 + y * c - z * s, -0.25 + y * s + z * c)
        self.assertTrue(close(sc.reference_positions("end")[4], want), (sc.reference_positions("end")[4], want))

    def test_the_half_vertex_is_the_mean_of_its_two_joints(self):
        posed = sc.posed_bones(sc.POSES[2][2])
        p = sc.VERTICES[3][0]
        each = [sc.rt_apply(sc.rt_compose(posed[i], sc.rt_inverse(b["rest"])), p) for i, b in enumerate(sc.BONES)]
        want = tuple((a + b) / 2 for a, b in zip(*each))
        self.assertTrue(close(sc.reference_positions("end")[3], want))
        self.assertFalse(close(each[0], each[1], 1e-3), "the two joints must move the vertex differently")

    def test_sampling_takes_keys_or_held_values_only(self):
        times = [0.0, 0.5, 1.0]
        self.assertEqual(sc.key_value(times, [(1,), (2,), (3,)], 0.5), [2])
        self.assertEqual(sc.key_value([0.0, 1.0], [(4,), (4,)], 0.5), [4])  # held between two equal keys
        with self.assertRaises(sc.PoseError):
            sc.key_value([0.0, 1.0], [(1,), (3,)], 0.5)  # never interpolated
        with self.assertRaises(sc.PoseError):
            sc.key_value(times, [(1,), (2,), (3,)], 1.5)


def run(control=None):
    doc, binary = sc.reference_gltf()
    if control:
        doc, binary = sc.CONTROLS[control][0](doc, binary)
    view = sc.gltf_view(doc, binary)
    calls = []
    pose = view["pose"]
    view["pose"] = lambda name: calls.append(name) or pose(name)
    return sc.check(view), calls, pose


class GltfChecks(unittest.TestCase):
    """A glTF written straight from the reference, and copies with one fault each."""

    def test_the_reference_gltf_passes_every_stage(self):
        result, calls, _ = run()
        self.assertTrue(result["ok"], sc.report(result, "reference"))
        self.assertEqual(result["stages"], {"structure": "pass", "bind": "pass", "pose": "pass"})
        self.assertEqual(sorted(calls), ["bind", "end", "mid"])
        for name in ("bind", "mid", "end"):
            self.assertLessEqual(result["pose_error"][name], sc.TOLERANCE)

    def rejected(self, control, guard, stage="structure"):
        result, calls, _ = run(control)
        self.assertFalse(result["ok"], f"{control} passed")
        self.assertEqual(sorted(result["failed"]), [guard], sc.report(result, control))
        self.assertEqual(result["stages"][stage], "fail")
        self.assertEqual(result["stages"]["pose"], "not evaluated")
        self.assertEqual(calls, [], f"{control}: a pose was evaluated after a failed invariant")
        return result

    def test_a_swapped_palette_is_rejected_by_palette(self):
        self.rejected("palette-swapped", "palette")

    def test_a_transposed_inverse_bind_matrix_is_rejected_by_inverse_bind(self):
        self.rejected("matrix-transposed", "inverse-bind", stage="bind")

    def test_an_invalid_joint_index_is_rejected_by_joint_range(self):
        self.rejected("joint-index-invalid", "joint-range")

    def test_all_zero_weights_are_rejected_by_weight_sum(self):
        self.rejected("weights-zero", "weight-sum")

    def test_weights_summing_to_a_half_are_rejected_by_weight_sum(self):
        self.rejected("weights-halved", "weight-sum")

    def test_a_second_skeleton_with_the_wrong_binding_is_rejected_by_binding_before_anything_animates(self):
        result = self.rejected("wrong-skeleton", "binding")
        self.assertEqual(result["stages"]["bind"], "not evaluated")

    def test_a_child_joint_before_its_parent_is_rejected_by_parent_order(self):
        self.rejected("joints-reordered", "parent-order")

    def test_a_plausible_pose_cannot_pass_a_failed_invariant(self):
        # The reordered joints pose exactly like the reference, yet the parent-order invariant fails and the check
        # rejects the skin without looking at any pose.
        result, calls, pose = run("joints-reordered")
        doc, binary = sc.CONTROLS["joints-reordered"][0](*sc.reference_gltf())
        view = sc.gltf_view(doc, binary)
        matched = sc.match_vertices(view)
        for name in ("bind", "mid", "end"):
            want = sc.reference_positions(name)
            for v, p in enumerate(pose(name)):
                self.assertTrue(close(p, want[matched[v]], sc.TOLERANCE), f"{name}: vertex {v} is not plausible")
        self.assertFalse(result["ok"])
        self.assertEqual(calls, [])

    def test_a_palette_fault_is_invisible_at_the_bind_pose(self):
        # Why a bind-pose comparison alone proves nothing about the palette: every vertex is still in place.
        doc, binary = sc.CONTROLS["palette-swapped"][0](*sc.reference_gltf())
        view = sc.gltf_view(doc, binary)
        matched = sc.match_vertices(view)
        want = sc.reference_positions("bind")
        for v, p in enumerate(view["pose"]("bind")):
            self.assertTrue(close(p, want[matched[v]], sc.TOLERANCE))
        self.assertFalse(sc.check(view)["ok"])

    def test_a_pose_with_no_key_at_its_time_fails_the_pose_stage(self):
        doc, binary = sc.reference_gltf()
        times = doc["animations"][0]["samplers"][0]["input"]
        binary = bytearray(binary)
        sc._rewrite(doc, binary, times, lambda r, t: [0.45] if r == 1 else t)
        result = sc.check(sc.gltf_view(doc, bytes(binary)))
        self.assertFalse(result["ok"])
        self.assertEqual(sorted(result["failed"]), ["pose"])
        self.assertIn("no key at 0.5 s", " ".join(result["failed"]["pose"]))

    def test_every_control_names_its_guard(self):
        for name, (_, guard) in sc.CONTROLS.items():
            self.assertIn(guard, sc.GUARDS, name)


def godot_facts(step=True):
    """What tests/godot_check.gd reports for the rig, worked out from the reference: weights as 16-bit fractions
    (as Godot stores them) when step is true."""
    names = [b["name"] for b in sc.BONES]

    def rows(rt):
        m = sc.rt_matrix(rt)
        return m[0] + m[1] + m[2]
    flat_v, flat_j, flat_w = [], [], []
    for p, weights in sc.VERTICES:
        flat_v += list(p)
        js = [names.index(n) for n in weights] + [0] * (4 - len(weights))
        ws = [round(w * 65535) / 65535 if step else w for w in weights.values()] + [0.0] * (4 - len(weights))
        flat_j += js
        flat_w += ws
    posed = {}
    for name, _, pose in sc.POSES:
        bones = sc.posed_bones(pose)
        skins = [sc.rt_compose(bones[i], sc.rt_inverse(b["rest"])) for i, b in enumerate(sc.BONES)]
        out = []
        for v, (p, _) in enumerate(sc.VERTICES):
            acc = [0.0, 0.0, 0.0]
            for j, w in zip(flat_j[4 * v:4 * v + 4], flat_w[4 * v:4 * v + 4]):
                q = sc.rt_apply(skins[j], p)
                acc = [a + w * x for a, x in zip(acc, q)]
            out += acc
        posed[name] = out
    identity = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0]
    return {"bones": names, "parents": [-1 if b["parent"] is None else b["parent"] for b in sc.BONES],
            "global_rests": [rows(b["rest"]) for b in sc.BONES],
            "binds": [{"name": n, "bone": i, "pose": rows(sc.rt_inverse(sc.BONES[i]["rest"]))}
                      for i, n in enumerate(names)],
            "mesh_to_skeleton": identity, "skeleton_to_root": identity, "influences": 4,
            "vertices": flat_v, "joints": flat_j, "weights": flat_w, "posed": posed}


class GodotChecks(unittest.TestCase):
    """Godot's view of the skin, from the facts tests/godot_check.gd reports."""

    def test_godot_facts_with_16_bit_weights_pass(self):
        result = sc.check(sc.godot_view(godot_facts()))
        self.assertTrue(result["ok"], sc.report(result, "godot"))

    def test_16_bit_weights_are_outside_the_plain_tolerance(self):
        # The weight step is needed: at the plain tolerance alone the 50/50 vertex's weights fail.
        view = sc.godot_view(godot_facts())
        view["step"] = 0.0
        self.assertIn("weight-sum", sc.check(view)["failed"])

    def test_a_weight_eight_steps_off_is_rejected(self):
        facts = godot_facts()
        facts["weights"][12] -= 8 / 65535
        self.assertIn("weight-sum", sc.check(sc.godot_view(facts))["failed"])

    def test_a_bind_index_out_of_range_is_rejected(self):
        facts = godot_facts()
        facts["joints"][0] = 5
        self.assertEqual(sorted(sc.check(sc.godot_view(facts))["failed"]), ["joint-range"])

    def test_a_transposed_bind_pose_is_rejected(self):
        facts = godot_facts()
        m = sc.rows_3x4(facts["binds"][1]["pose"])
        t = [[m[c][r] for c in range(4)] for r in range(4)]
        facts["binds"][1]["pose"] = t[0] + t[1] + t[2]
        self.assertEqual(sorted(sc.check(sc.godot_view(facts))["failed"]), ["inverse-bind"])

    def test_a_bind_naming_no_bone_of_the_skeleton_is_rejected(self):
        facts = godot_facts()
        facts["binds"][1]["bone"] = -1
        self.assertIn("binding", sc.check(sc.godot_view(facts))["failed"])

    def test_a_pose_godot_could_not_set_fails_the_pose_stage(self):
        facts = godot_facts()
        facts["posed"]["mid"] = "no bone lower in the skeleton"
        result = sc.check(sc.godot_view(facts))
        self.assertEqual(sorted(result["failed"]), ["pose"])

    def test_a_pose_off_by_more_than_the_tolerance_fails(self):
        facts = godot_facts()
        facts["posed"]["end"][0] += 1e-3
        self.assertEqual(sorted(sc.check(sc.godot_view(facts))["failed"]), ["pose"])


if __name__ == "__main__":
    unittest.main()
