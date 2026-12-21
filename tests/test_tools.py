"""Pure-Python tests of the winding, placement and batch helpers. Run: python3 -m unittest discover -s tests"""
import math
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spindle.core import batch  # noqa: E402
from spindle.core.placement import f32, patch_basis, patch_position  # noqa: E402
from spindle.core.winding import edge_conflicts, orient  # noqa: E402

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
