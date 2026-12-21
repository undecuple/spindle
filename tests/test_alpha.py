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


def test_keeps(compare, cutoff):
    """The bytes the material's own alpha test keeps."""
    if compare == "GREATER":
        return [b for b in BYTES if b / 255 > cutoff]
    return [b for b in BYTES if b / 255 >= cutoff]


CUTOFFS = ([0.5, 0.3337, 0.999, 0.25, 0.75, 0.0, 1.0, 1e-9, 1 - 1e-9] + [k / 255 for k in BYTES]
           + [random.Random(13).random() for _ in range(500)])


class MaskCutoffTest(unittest.TestCase):
    def exact(self, compare):
        """Every cutoff, in float32 and in double: MASK keeps exactly the bytes the test keeps."""
        wrong = []
        for cutoff in CUTOFFS:
            want = test_keeps(compare, cutoff)
            for kind, got in mask_keeps(schema.mask_cutoff(compare, cutoff)).items():
                if got != want:
                    wrong.append(f"{cutoff!r} {kind}: keeps {len(got)} from {got[:1]}, want {len(want)} from "
                                 f"{want[:1]}")
        self.assertEqual(wrong, [], f"{compare}: {len(wrong)} of {2 * len(CUTOFFS)} cases wrong, first "
                                    f"{wrong[:3]}")

    def test_greater_keeps_exactly_the_bytes_above(self):
        self.exact("GREATER")

    def test_gequal_keeps_exactly_the_bytes_at_or_above(self):
        self.exact("GEQUAL")

    def test_greater_boundaries(self):
        self.assertEqual(mask_keeps(schema.mask_cutoff("GREATER", 0.5))["double"][0], 128)
        self.assertEqual(schema.mask_cutoff("GREATER", 0.5), 0.5)  # 127.5 / 255
        self.assertEqual(mask_keeps(schema.mask_cutoff("GREATER", 0.0))["double"], list(range(1, 256)))
        self.assertEqual(mask_keeps(schema.mask_cutoff("GREATER", 254 / 255))["double"], [255])
        self.assertIsNone(schema.mask_cutoff("GREATER", 1.0))  # no alpha is above 1: nothing is kept

    def test_gequal_boundaries(self):
        self.assertEqual(schema.mask_cutoff("GEQUAL", 0.5), 0.5)  # first 128: 127.5 / 255 is exactly 0.5
        self.assertEqual(mask_keeps(schema.mask_cutoff("GEQUAL", 0.5))["double"], list(range(128, 256)))
        self.assertEqual(schema.mask_cutoff("GEQUAL", 0.0), 0.0)  # first 0: never below 0 (glTF needs >= 0)
        for kind, got in mask_keeps(schema.mask_cutoff("GEQUAL", 0.0)).items():
            self.assertEqual(got, list(BYTES), kind)
        self.assertEqual(schema.mask_cutoff("GEQUAL", 190 / 255), 189.5 / 255)
        self.assertEqual(mask_keeps(schema.mask_cutoff("GEQUAL", 190 / 255))["double"], list(range(190, 256)))
        self.assertEqual(schema.mask_cutoff("GEQUAL", 1.0), 254.5 / 255)
        self.assertEqual(mask_keeps(schema.mask_cutoff("GEQUAL", 1.0))["double"], [255])
        self.assertIsNone(schema.mask_cutoff("GEQUAL", 1 + 1e-9))  # no alpha reaches it: nothing is kept

    def test_cutoff_stays_in_range(self):
        for compare in ("GREATER", "GEQUAL"):
            for cutoff in CUTOFFS:
                result = schema.mask_cutoff(compare, cutoff)
                if result is not None:
                    self.assertTrue(0 <= result < 1, f"{compare} {cutoff!r} -> {result!r}")
                    self.assertTrue(compare == "GEQUAL" or result > 0, f"{compare} {cutoff!r} -> {result!r}")


if __name__ == "__main__":
    unittest.main()
