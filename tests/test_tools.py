"""Pure-Python tests of the winding, placement and batch helpers. Run: python3 -m unittest discover -s tests"""
import math
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spindle.core import batch, placement  # noqa: E402
from spindle.core.placement import f32, patch_basis, patch_position  # noqa: E402
from spindle.core.winding import edge_conflicts, orient  # noqa: E402
from spindle.formats import rc  # noqa: E402
from spindle.formats.rc import neutral  # noqa: E402

SQUARE = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)]


class WindingTests(unittest.TestCase):
    def test_alternating_strip(self):
        faces = [(0, 1, 2), (1, 2, 3)]
        self.assertEqual(edge_conflicts(faces), 1)
        fixed, flipped = orient(SQUARE, faces, [(0, 0, 2)] * 4)
        self.assertEqual((fixed, flipped), ([(0, 1, 2), (1, 3, 2)], 1))
        self.assertEqual(edge_conflicts(fixed), 0)
        self.assertEqual(orient(SQUARE, fixed, [(0, 0, 1)] * 4), (fixed, 0))

    def test_opposite_islands(self):
        points = [(x, y, 0) for _ in range(2) for x, y in [(0, 0), (1, 0), (0, 1)]]
        normals = [(0, 0, n) for n in (-1, 1) for _ in range(3)]
        self.assertEqual(orient(points, [(0, 1, 2), (3, 4, 5)], normals), ([(0, 2, 1), (3, 4, 5)], 1))

    def test_no_normals_keep_seed(self):
        self.assertEqual(orient(SQUARE, [(0, 2, 1), (1, 3, 2)]), ([(0, 2, 1), (1, 2, 3)], 1))

    def test_nonmanifold_is_left_alone(self):
        points = SQUARE + [(2, 2, 0)]
        faces = [(0, 1, 2), (0, 1, 3), (0, 1, 4)]
        self.assertEqual(orient(points, faces), (faces, 0))

    def test_quads(self):
        points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0), (2, 1, 0)]
        faces = [(0, 1, 2, 3), (1, 4, 5, 2)[::-1]]
        fixed, flipped = orient(points, faces, [(0, 0, 1)] * 6)
        self.assertEqual(flipped, 1)
        self.assertEqual(edge_conflicts(fixed), 0)


class PlacementTests(unittest.TestCase):
    def test_columns_and_padding(self):
        record = bytearray(range(128))
        original = bytes(record)
        columns = ((0, 2, 0), (-3, 0, 0), (0, 0, 4))
        patch_basis(record, 16, columns)
        for i, column in enumerate(columns):
            offset = 16 + i * 16
            self.assertEqual(struct.unpack_from(">3f", record, offset), column)
            self.assertEqual(record[offset + 12:offset + 16], original[offset + 12:offset + 16])
        self.assertEqual(record[:16], original[:16])
        self.assertEqual(record[64:], original[64:])

    def test_little_endian_and_stride(self):
        record = bytearray(96)
        patch_basis(record, 0, ((1, 0, 0), (0, 1, 0), (0, 0, 1)), stride=32, endian="<")
        self.assertEqual(struct.unpack_from("<3f", record, 64), (0, 0, 1))

    def test_reject_singular_or_unrepresentable(self):
        record = bytearray(64)
        for column in [(0, 0, 0), (1, 2, 0), (0, 0, math.nan), (0, 0, math.inf), (0, 0, 1e50)]:
            with self.subTest(column=column), self.assertRaises(ValueError):
                patch_basis(record, 0, [(1, 0, 0), (0, 1, 0), column])
            self.assertEqual(record, bytes(64))

    def test_positions_preserve_signed_zero(self):
        record = bytearray(64)
        struct.pack_into(">3f", record, 48, -0.0, 10, 1.125)
        original = bytes(record)
        units = f32(0.9144)
        pos = (0, -f32(1.125 * units), f32(10 * units))
        self.assertFalse(patch_position(record, 0, pos, units, True))
        self.assertEqual(record, original)
        self.assertTrue(patch_position(record, 0, (0, pos[1], 2 * pos[2]), units, True))
        self.assertEqual(record[:52], original[:52])
        self.assertEqual(record[56:], original[56:])
        self.assertAlmostEqual(struct.unpack_from(">f", record, 52)[0], 20)

    def test_position_write_is_all_or_nothing(self):
        # A bad later axis is refused before the earlier axes are written: the record stays byte for byte.
        for y_up in (False, True):
            for bad in [(2, math.nan, 0), (2, 0, math.nan), (2, math.inf, 0), (2, 0, -math.inf), (2, 0, 1e50)]:
                record = bytearray(64)
                with self.subTest(y_up=y_up, position=bad), self.assertRaises(ValueError):
                    patch_position(record, 0, bad, 1.0, y_up)
                self.assertEqual(record, bytes(64))
        # A position that overflows only once divided by the units is refused the same way.
        record = bytearray(64)
        with self.assertRaises(ValueError):
            patch_position(record, 0, (2, 0, 3e38), 0.5)
        self.assertEqual(record, bytes(64))

    def test_position_replaces_a_non_finite_stored_value(self):
        record = bytearray(64)
        struct.pack_into(">3f", record, 48, 1, math.nan, 3)
        self.assertTrue(patch_position(record, 0, (1, 2, 3)))
        self.assertEqual(struct.unpack_from(">3f", record, 48), (1, 2, 3))

    def test_source_matrix_from_reader_text_and_numbers(self):
        values = [1, 0.25, 0, 7, 0, 1, 0, 8, 0, 0, 2, 9, -1000.5, 3.0e-7, -0.0, 1]
        for raw in (neutral.floats(values), values, tuple(float(v) for v in values)):
            with self.subTest(raw=raw):
                decoded = placement.source_matrix(raw)
                self.assertEqual(decoded, [float(v) for v in values])
                self.assertTrue(all(type(v) is float for v in decoded))
        self.assertEqual(math.copysign(1, placement.source_matrix(neutral.floats(values))[14]), -1)  # signed zero
        # A fourth lane may hold unrelated data that reads as a NaN float (a Shrub's u32 at +0x3C).
        lanes = list(values)
        lanes[15] = struct.unpack(">f", bytes.fromhex("ffff0080"))[0]
        self.assertTrue(math.isnan(placement.source_matrix(neutral.floats(lanes))[15]))
        self.assertTrue(math.isnan(placement.source_matrix(lanes)[15]))

    def test_source_matrix_of_the_hd_reader(self):
        # The HD fixture through the real reader: every placement's text decodes to the record's own floats.
        import test_rc_hd_level as hd_fixture
        with tempfile.TemporaryDirectory() as d:
            engine = hd_fixture.engine_blob()
            level = hd_fixture.write_level(os.path.join(d, "src"), engine, hd_fixture.vram_blob())
            scene = rc.read_level(level, {"game": "rc1", "texture_dir": os.path.join(d, "tex")})
        placed = [o for o in scene["objects"] if "source_matrix" in o.get("properties", {})]
        self.assertIn("Tie_0018_00000", [o["name"] for o in placed])
        for obj in placed:
            props = obj["properties"]
            with self.subTest(obj=obj["name"]):
                self.assertIsInstance(props["source_matrix"], str)
                decoded = placement.source_matrix(props["source_matrix"])
                at = props["source_offset"]
                self.assertEqual(struct.pack(">16f", *decoded), engine[at:at + 64])

    def test_source_matrix_refuses_bad_input(self):
        good = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
        text = neutral.floats(good).split()
        cases = {
            "15 numbers": good[:15], "17 numbers": good + [0], "15 values as text": " ".join(text[:15]),
            "empty text": "", "17 values as text": " ".join(text + ["0"]),
            "a word": " ".join(text[:5] + ["x"] + text[6:]), "a None": good[:5] + [None] + good[6:],
            "a text entry in a list": good[:5] + ["1"] + good[6:], "a bool": good[:5] + [True] + good[6:],
            "bytes": bytes(64), "a number": 1.0, "None": None,
        }
        for i in (0, 5, 10, 12, 13, 14):      # the basis columns' x, y, z and the position
            for name, bad in (("nan", math.nan), ("inf", math.inf), ("-inf", -math.inf)):
                cases[f"{name} at {i}"] = good[:i] + [bad] + good[i + 1:]
                cases[f"{name} at {i} as text"] = " ".join(text[:i] + [name] + text[i + 1:])
        for name, bad in cases.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                placement.source_matrix(bad)


class BatchTests(unittest.TestCase):
    def test_fresh_process_and_skip(self):
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / "level.bin"
            source.touch()
            output, blend = Path(d) / "level.glb", Path(d) / "level.blend"
            calls = []

            def process(cmd, check):
                # The build writes into a staging folder beside the outputs; the read-back checks the staged .blend.
                self.assertTrue(check)
                calls.append(cmd)
                if "cli.py" in cmd[6]:
                    self.assertEqual(cmd[8:10], ["read", "demo.level"])
                    self.assertIn("--option", cmd)
                    staged_glb, staged_blend = Path(cmd[11]), Path(cmd[-1])
                    self.assertEqual(cmd[-2], "--blend")
                    self.assertEqual((staged_glb.name, staged_blend.name), (output.name, blend.name))
                    self.assertTrue(staged_glb.parent.name.startswith(batch.STAGING))
                    self.assertEqual(staged_glb.parent.parent, output.parent.resolve())
                    self.assertFalse(output.exists())
                    staged_glb.write_bytes(b"glb")
                    staged_blend.write_bytes(b"blend")
                else:
                    self.assertTrue(cmd[6].endswith("readback.py"))
                    self.assertEqual(cmd[-1], calls[0][-1])
                    self.assertFalse(blend.exists())

            jobs = [{"reader": "demo.level", "input": str(source), "output": str(output), "blend": str(blend),
                     "options": {"lod": "0"}}]
            self.assertEqual(batch.run(jobs, runner=process), 1)
            self.assertEqual((output.read_bytes(), blend.read_bytes()), (b"glb", b"blend"))
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["level.bin", "level.blend", "level.glb"])
            with self.assertRaises(FileExistsError):
                batch.run(jobs, runner=process)
            self.assertEqual(batch.run(jobs, skip_existing=True, runner=process), 0)
            self.assertEqual(len(calls), 2)

    def test_no_output_is_a_failure(self):
        with tempfile.TemporaryDirectory() as d:
            calls = []
            jobs = [{"reader": None, "input": str(Path(d) / "scene.json"), "output": str(Path(d) / "out.glb")}]
            with self.assertRaises(FileNotFoundError):
                batch.run(jobs, runner=lambda cmd, check: calls.append(cmd))
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][8], "scene")

    def test_duplicate_outputs_and_cli_errors(self):
        with tempfile.TemporaryDirectory() as d:
            job = {"input": "a", "output": str(Path(d) / "same.glb")}
            with self.assertRaises(ValueError):
                batch.run([job, dict(job)], runner=lambda cmd, check: None)
            bad = Path(d) / "jobs.json"
            bad.write_text("[]")
            with self.assertRaises(SystemExit):
                batch.main([str(bad)])


if __name__ == "__main__":
    unittest.main()
