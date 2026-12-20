"""Patch 4x4 float placement records in place, without round-tripping untouched fields (adapted from rc-blender).

Many formats store an object's placement as a 4x4 float matrix: three basis columns of 16 bytes each (x, y, z and
a fourth lane that may hold unrelated data) followed by the position. These helpers write only what changed, keep
the fourth lanes and signed zeros, and refuse values the format can't hold. The layout offsets and byte order are
parameters; the defaults match a big-endian matrix with columns at +0, +16, +32 and the position at +48.
"""
import math
import struct
from contextlib import contextmanager

FLOAT_MAX = 3.4028234663852886e38


def f32(x):
    """Round to the nearest 32-bit float, refusing non-finite or out-of-range values."""
    if not math.isfinite(x) or abs(x) > FLOAT_MAX:
        raise ValueError("Non-finite or out-of-range placement")
    return struct.unpack("<f", struct.pack("<f", x))[0]


def patch_position(payload, offset, world, units=1.0, y_up=False, position_offset=48, endian=">"):
    """Write a world position (Blender axes, metres) into the record at offset. Returns True if anything changed.

    Axes whose stored value already rounds to the same float are left untouched, which keeps signed zeros."""
    x, y, z = world
    position = (x, z, -y) if y_up else (x, y, z)
    changed = False
    for axis, value in enumerate(position):
        at = offset + position_offset + 4 * axis
        previous = struct.unpack_from(endian + "f", payload, at)[0]
        if f32(previous * units) == f32(value):
            continue
        struct.pack_into(endian + "f", payload, at, f32(value / units))
        changed = True
    return changed


def patch_basis(payload, offset, columns, stride=16, endian=">"):
    """Write three XYZ basis columns at offset, offset + stride, offset + 2 * stride. Fourth lanes are kept.

    Raises ValueError for non-finite values or a singular basis, leaving the payload unchanged."""
    values = tuple(tuple(f32(x) for x in column) for column in columns)
    (a, b, c), (d, e, f), (g, h, i) = values
    det = a * (e * i - f * h) - d * (b * i - c * h) + g * (b * f - c * e)
    volume = math.prod(math.hypot(*column) for column in values)
    if abs(det) <= 1e-7 * volume:
        raise ValueError("Cannot write a singular placement basis")
    for j, column in enumerate(values):
        struct.pack_into(endian + "3f", payload, offset + stride * j, *column)


@contextmanager
def basis_editor(y_up, key="source_matrix"):
    """Yield edit(payload, offset, obj) -> bool, which writes obj's edited basis back into its source record.

    obj[key] holds the source matrix as 16 floats, columns first (as read from the record). The editor reproduces
    Blender's import decomposition, so an untouched object writes nothing, and it applies the world-space edit to
    the source basis, keeping any shear Blender's location/rotation/scale can't represent. Needs bpy."""
    import bpy
    from mathutils import Matrix

    axis = Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0))) if y_up else Matrix.Identity(3)
    reference = bpy.data.objects.new("Spindle placement reference", None)

    def edit(payload, offset, obj, stride=16, endian=">"):
        raw = obj[key]
        original = Matrix([raw[i:i + 3] for i in (0, 4, 8)]).transposed()
        # Mirror the importer exactly: even multiplying by identity can lose signed zeros that matter to the
        # Euler decomposition at branch boundaries.
        reference.matrix_world = (axis @ original if y_up else original).to_4x4()
        baseline = reference.matrix_basis.to_3x3()
        current = obj.matrix_world.to_3x3()
        if all(math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-7)
               for u, v in zip(baseline, current) for a, b in zip(u, v)):
            return False
        change = axis.transposed() @ current @ baseline.inverted() @ axis
        patch_basis(payload, offset, (change @ original).col, stride, endian)
        return True

    try:
        yield edit
    finally:
        bpy.data.objects.remove(reference)
