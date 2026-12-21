"""Pure-Python tests of the alpha cutoff rule (schema.mask_cutoff): for every byte of 8-bit alpha, glTF MASK with
the exported cutoff keeps exactly what the material's alpha test keeps. Run: python3 -m unittest discover -s tests"""
import os
import random
import struct
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from spindle.core import schema  # noqa: E402

BYTES = range(256)


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def mask_keeps(cutoff):
    """The bytes glTF MASK keeps (alpha >= alphaCutoff) with this exported cutoff, or none for None, checked with
    the cutoff as Blender stores and exports it (float32) against the byte as a double and as a float32."""
    if cutoff is None:
        return {"double": [], "float32": []}
    stored = f32(cutoff)
    return {"double": [b for b in BYTES if b / 255 >= stored],
            "float32": [b for b in BYTES if f32(b / 255) >= stored]}


CUTOFFS = ([0.5, 0.3337, 0.999, 0.25, 0.75, 1e-9, 1 - 1e-9] + [k / 255 for k in BYTES]
           + [random.Random(13).random() for _ in range(500)])


class MaskCutoffTest(unittest.TestCase):
    def test_greater_keeps_exactly_the_bytes_above(self):
        for cutoff in CUTOFFS:
            want = [b for b in BYTES if b / 255 > cutoff]
            for kind, got in mask_keeps(schema.mask_cutoff("GREATER", cutoff)).items():
                self.assertEqual(got, want, f"GREATER {cutoff!r}, {kind}")

    def test_greater_boundaries(self):
        self.assertEqual(mask_keeps(schema.mask_cutoff("GREATER", 0.5))["double"][0], 128)
        self.assertEqual(schema.mask_cutoff("GREATER", 0.5), 0.5)  # 127.5 / 255
        self.assertEqual(mask_keeps(schema.mask_cutoff("GREATER", 0.0))["double"], list(range(1, 256)))
        self.assertEqual(mask_keeps(schema.mask_cutoff("GREATER", 254 / 255))["double"], [255])
        self.assertIsNone(schema.mask_cutoff("GREATER", 1.0))  # no alpha is above 1: nothing is kept

    def test_greater_cutoff_stays_in_range(self):
        for cutoff in CUTOFFS:
            result = schema.mask_cutoff("GREATER", cutoff)
            if result is not None:
                self.assertTrue(0 < result < 1, f"GREATER {cutoff!r} -> {result!r}")

    def test_gequal_is_mask_itself(self):
        for cutoff in CUTOFFS:
            self.assertEqual(schema.mask_cutoff("GEQUAL", cutoff), cutoff)


if __name__ == "__main__":
    unittest.main()
