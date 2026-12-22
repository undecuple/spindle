"""The clip timing evidence check (tests/timing_check.py) without Blender: the interior-peak fixture against times
worked out by hand, a GLB written straight from the source passing every stage, and each must-fail control (a
flattened source peak, a key off its clip's frame grid, keys out of order, a stale report) rejected by its own guard
before anything later is judged. Standard library only."""
import json
import os
import sys
import unittest
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import timing_check as tc  # noqa: E402
from spindle.core import schema  # noqa: E402


def linear(times, values, t):
    """A LINEAR sampler's value at t (held before the first key and after the last)."""
    if t <= times[0]:
        return values[0]
    for (t0, v0), (t1, v1) in zip(zip(times, values), zip(times[1:], values[1:])):
        if t <= t1:
            return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return values[-1]


class Fixture(unittest.TestCase):
    """The interior-peak clips themselves, checked by hand before any export."""

    def test_the_peak_clips_form_a_valid_neutral_scene(self):
        scene = {"schema": "spindle/scene", "version": 1, "name": "peaks", "units": {"up": "Y", "scale": 1.0},
                 "skeletons": [{"name": "chain", "bones": [
                     {"name": "root", "parent": None, "matrix": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0],
                                                                 [0, 0, 0, 1]], "length": 1.0}]}],
                 "animations": tc.peak_animations(), "objects": [{"name": "rig", "skeleton": 0}]}
        schema.validate(scene)

    def test_source_times_are_exact_fractions_of_each_clip_rate(self):
        plan = tc.peak_schedule()
        self.assertEqual(plan["pulse25"]["times"], [0, Fraction(1, 25), Fraction(3, 25), 1])
        self.assertEqual(plan["film24"]["times"], [0, Fraction(7, 24), 1])
        # 30000/1001 is kept exact: frame 30 is 1.001 s, never 1 s.
        self.assertEqual(plan["ntsc30"]["fps"], Fraction(30000, 1001))
        self.assertEqual(plan["ntsc30"]["times"], [0, Fraction(13013, 30000), Fraction(1001, 1000)])

    def test_rounding_the_ntsc_rate_to_30_would_move_its_keys(self):
        ntsc = tc.peak_schedule()["ntsc30"]["times"]
        # 13 frames at 30000/1001 fps are 0.43 ms later than 13 frames at 30 fps: 43 times the timing tolerance.
        self.assertGreater(abs(float(ntsc[1]) - 13 / 30), 40 * tc.TOLERANCE)
        self.assertGreater(tc._grid_error(float(ntsc[1]), Fraction(30)), 40 * tc.TOLERANCE)

    def test_each_peak_is_an_interior_key_off_the_30_hz_grid(self):
        plan = tc.peak_schedule()
        for name, peak in tc.PEAKS.items():
            times = plan[name]["times"]
            self.assertIn(peak["time"], times[1:-1], name)
            # Off the grid by far more than the timing tolerance (the NTSC peak by the least: 0.43 ms).
            self.assertGreater(tc._grid_error(float(peak["time"]), Fraction(tc.BAKE_HZ)), 40 * tc.TOLERANCE, name)

    def test_a_30_hz_bake_loses_the_25_fps_peak(self):
        # Why the fixture matters: resampled at Godot's default 30 Hz, the pulse never comes near its height.
        times = [float(t) for t in tc.peak_schedule()["pulse25"]["times"]]
        xs = [v[0] for v in tc.PEAK_SCENE["pulse25"]["location"]]
        baked = [linear(times, xs, k / tc.BAKE_HZ) for k in range(tc.BAKE_HZ + 1)]
        self.assertLess(max(baked), 0.84)
        own = [linear(times, xs, k / 25) for k in range(26)]
        self.assertEqual(max(own), 1.0)

    def test_flattening_leaves_no_peak_in_the_source(self):
        flat = {a["name"]: a for a in tc.peak_animations(flatten=("pulse25",))}
        xs = [v[0] for v in flat["pulse25"]["tracks"][0]["location"]]
        self.assertEqual(xs[:3], [0, 0, 0])
        self.assertEqual(flat["film24"], {a["name"]: a for a in tc.peak_animations()}["film24"])


def run(control=None):
    glb_bytes = tc.reference_glb()
    if control:
        glb_bytes, report = tc.CONTROLS[control][0](glb_bytes)
    else:
        report = tc.evidence(glb_bytes, tc.peak_schedule())
    return tc.check(glb_bytes, report)


class Evidence(unittest.TestCase):
    """The report itself."""

    def test_the_report_lists_each_clip_rate_and_times_bound_to_the_glb(self):
        glb_bytes = tc.reference_glb()
        report = json.loads(tc.dumps(tc.evidence(glb_bytes, tc.peak_schedule())))
        self.assertEqual(report["schema"], tc.SCHEMA)
        self.assertEqual(len(report["glb_sha256"]), 64)
        self.assertEqual(report["clips"]["ntsc30"]["fps"], [30000, 1001])
        self.assertEqual(report["clips"]["pulse25"]["times"], [0.0, 0.04, 0.12, 1.0])
        self.assertEqual(report["clips"]["pulse25"]["node"], "root")
        self.assertTrue(tc.check(glb_bytes, report)["ok"])

    def test_the_reference_glb_holds_each_source_key(self):
        doc, binary = tc.unpack(tc.reference_glb())
        times, values, interpolation = tc.channel(doc, binary, "pulse25", "root", "translation")
        self.assertEqual(interpolation, "LINEAR")
        self.assertEqual([round(t, 6) for t in times], [0.0, 0.04, 0.12, 1.0])
        self.assertEqual([v[0] for v in values], [0.0, 1.0, 0.0, 0.5])


class Checks(unittest.TestCase):
    """The reference GLB, and copies with one fault each."""

    def test_the_reference_glb_passes_every_stage(self):
        result = run()
        self.assertTrue(result["ok"], tc.report_text(result, "reference"))
        self.assertEqual(result["stages"], {"evidence": "pass", "times": "pass", "pose": "pass"})

    def rejected(self, control, guard, stage):
        result = run(control)
        self.assertFalse(result["ok"], f"{control} passed")
        self.assertEqual(sorted(result["failed"]), [guard], tc.report_text(result, control))
        self.assertEqual(result["stages"][stage], "fail")
        later = [s for s, _ in tc.STAGES][[s for s, _ in tc.STAGES].index(stage) + 1:]
        for s in later:
            self.assertEqual(result["stages"][s], "not evaluated", f"{control}: stage {s} ran after a failure")
        return " ".join(result["failed"][guard])

    def test_a_flattened_source_peak_is_rejected_by_peak(self):
        text = self.rejected("peak-flattened", "peak", "pose")
        self.assertIn("pulse25: the peak at 0.040000 s is 0, expected 1", text)
        self.assertIn("is no peak", text)

    def test_a_key_off_the_frame_grid_is_rejected_by_timestamps(self):
        text = self.rejected("time-off-grid", "timestamps", "times")
        self.assertIn("pulse25: key at 0.990000 s is off the 25 fps grid", text)

    def test_keys_out_of_order_are_rejected_by_timestamps(self):
        text = self.rejected("times-out-of-order", "timestamps", "times")
        self.assertIn("film24: key 2 at 0.291667 s is out of order", text)

    def test_a_stale_report_is_rejected_by_digest(self):
        text = self.rejected("report-stale", "digest", "evidence")
        self.assertIn("stale report", text)

    def test_the_digest_covers_every_byte_of_the_glb(self):
        glb_bytes = tc.reference_glb()
        report = tc.evidence(glb_bytes, tc.peak_schedule())
        # One JSON padding byte more: the same document, other bytes.
        doc, binary = tc.unpack(glb_bytes)
        changed = tc.pack(dict(doc, asset=dict(doc["asset"], generator=doc["asset"]["generator"] + " ")), binary)
        self.assertNotEqual(changed, glb_bytes)
        self.assertEqual(sorted(tc.check(changed, report)["failed"]), ["digest"])

    def test_a_report_of_another_kind_is_rejected_by_digest(self):
        glb_bytes = tc.reference_glb()
        report = dict(tc.evidence(glb_bytes, tc.peak_schedule()), schema="something else")
        self.assertEqual(sorted(tc.check(glb_bytes, report)["failed"]), ["digest"])

    def test_a_report_whose_times_are_not_the_source_is_rejected_by_timestamps(self):
        glb_bytes = tc.reference_glb()
        report = tc.evidence(glb_bytes, tc.peak_schedule())
        report["clips"]["film24"]["times"][1] = 0.3
        result = tc.check(glb_bytes, report)
        self.assertEqual(sorted(result["failed"]), ["timestamps"])
        self.assertIn("film24: the report's times", " ".join(result["failed"]["timestamps"]))

    def test_an_ntsc_rate_rounded_to_30_is_rejected_by_timestamps(self):
        glb_bytes = tc.reference_glb()
        report = tc.evidence(glb_bytes, tc.peak_schedule())
        report["clips"]["ntsc30"]["fps"] = [30, 1]
        self.assertEqual(sorted(tc.check(glb_bytes, report)["failed"]), ["timestamps"])

    def test_a_peak_a_little_low_is_rejected_by_peak(self):
        glb_bytes = tc.rewrite(tc.reference_glb(), "ntsc30", "root", "translation", "output",
                               lambda rows: [rows[0], [0, 0, 1.99], rows[2]])
        result = tc.check(glb_bytes, tc.evidence(glb_bytes, tc.peak_schedule()))
        self.assertEqual(sorted(result["failed"]), ["peak"])
        self.assertIn("ntsc30: the peak at 0.433767 s is 1.99, expected 2", " ".join(result["failed"]["peak"]))

    def test_a_missing_peak_clip_is_rejected(self):
        doc, binary = tc.unpack(tc.reference_glb())
        doc["animations"] = [a for a in doc["animations"] if a["name"] != "pulse25"]
        glb_bytes = tc.pack(doc, binary)
        result = tc.check(glb_bytes, tc.evidence(glb_bytes, tc.peak_schedule()))
        self.assertEqual(sorted(result["failed"]), ["timestamps"])
        self.assertIn("pulse25: no root translation channel", " ".join(result["failed"]["timestamps"]))

    def test_every_control_names_its_guard(self):
        for name, (_, guard) in tc.CONTROLS.items():
            self.assertIn(guard, tc.GUARDS, name)


if __name__ == "__main__":
    unittest.main()
