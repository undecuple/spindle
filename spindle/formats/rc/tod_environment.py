# Ported from Insomniac_Blender (Insomniac Asset IO), https://github.com/Tzeentchnet/Insomniac_Blender,
# release 0.7.9 (commit 8e44152): insomniac_asset_io/games/level_environment.py (parse_tod_environment) and
# insomniac_asset_io/games/old_engine_cubemaps.py (face_stride, read_cubemaps).
# Copyright (C) Insomniac Asset IO contributors.
# SPDX-License-Identifier: GPL-3.0-or-later
# Insomniac Asset IO is free software licensed under the GNU General Public License, version 3 or (at your option)
# any later version. The original files carry no per-file header; these lines restate the project's own licence
# statement (its LICENSE file and blender_manifest.toml).
#
# Changes for Spindle: standard library only; the values go raw into the root object's properties (the schema has no
# lights, fog or world), with the plausibility checks recorded rather than fatal; cubemap faces are written to the
# texture folder as PNG and listed, not resampled into a Blender world; a cube that cannot be read is recorded as
# cubemap.<i>.error and skipped, the other cubes still read (Insomniac_Blender skips all cubemaps with a warning).
"""Tools of Destruction level fog, bloom, global lighting and environment cubemaps (main.dat). See docs/formats-rc.md.

0x7100 holds one 0xF0 fog record (colour +0x40, near/far/amount +0x4C, bloom enabled +0x70, bloom mip weight and
history +0x74, extract scale/exponent/intensity +0x80, colour extract +0x8C); 0x8B00 one 0x80 lighting root (version
+0x00, light-volume count +0x08, ambient +0x20, two directional light colours +0x30/+0x40 and unit directions
towards them +0x50/+0x60). 0x5920 holds 0x20 texture descriptors with the cube bit set; payloads are six faces
(+X, -X, +Y, -Y, +Z, -Z), each with its mip chain, padded to 128 bytes, in main memory relative to 0x9650 or in
textures.dat. ReLunacy published these layouts, as Insomniac_Blender notes.
"""
import math

from . import MALFORMED, neutral
from .binary import read
from .tod_level import descriptor_image, reason

FOG, LIGHTING, CUBES, RESIDENT = 0x7100, 0x8B00, 0x5920, 0x9650
FACES = ("px", "nx", "py", "ny", "pz", "nz")       # +X, -X, +Y, -Y, +Z, -Z (OpenGL cube-map order)
MAX_CUBE = 1024


def single(main, kind, width):
    if kind not in main.sections:
        return None
    start, count, actual = main.sections[kind]
    if count != 1 or actual != width:
        raise ValueError(f"Section {kind:x} is {count} x {actual:#x}; expected one {width:#x} record")
    return start


def environment(main, props):
    """Fog, bloom and lighting values into props (raw records as hex, decoded values as text)."""
    d = main.data
    try:
        fog = single(main, FOG, 0xF0)
        light = single(main, LIGHTING, 0x80)
    except ValueError as error:
        props["environment.error"] = str(error)
        return
    if fog is not None:
        props["environment.fog_record"] = neutral.hexbytes(d[fog:fog + 0xF0])
        near, far, amount = read(d, fog + 0x4C, "3f")
        props["environment.fog_colour"] = neutral.floats(read(d, fog + 0x40, "3f"))
        props["environment.fog_near_far_amount"] = neutral.floats((near, far, amount))
        if not (all(math.isfinite(v) for v in (near, far, amount)) and 0 <= near < far and 0 <= amount <= 1):
            props["environment.fog_implausible"] = True
        if read(d, fog + 0x70)[0]:
            props["environment.bloom"] = neutral.floats(read(d, fog + 0x74, "2f") + read(d, fog + 0x80, "3f"))
            props["environment.bloom_colour_extract"] = bool(read(d, fog + 0x8C)[0])
    if light is not None:
        props["environment.lighting_record"] = neutral.hexbytes(d[light:light + 0x80])
        version, _, volumes = read(d, light, "3I")
        props["environment.lighting_version"] = version
        props["environment.light_volume_count"] = volumes
        props["environment.ambient"] = neutral.floats(read(d, light + 0x20, "3f"))
        for i in range(2):
            props[f"environment.light{i}_colour"] = neutral.floats(read(d, light + 0x30 + 0x10 * i, "3f"))
            props[f"environment.light{i}_direction"] = neutral.floats(read(d, light + 0x50 + 0x10 * i, "3f"))


MIP_BYTES = {1: 1, 2: 2, 3: 2, 4: 2, 5: 4, 11: 2}  # bytes per texel of the uncompressed later-game codes
BLOCK_BYTES = {6: 8, 7: 16, 8: 16}                  # bytes per 4x4 block of DXT1, DXT3, DXT5


def mip_size(code, size):
    """Bytes of one size x size mip of the later-game format code, or None for a code with no known size."""
    if code in BLOCK_BYTES:
        return max(1, (size + 3) // 4) ** 2 * BLOCK_BYTES[code]
    if code in MIP_BYTES:
        return size * size * MIP_BYTES[code]
    return None


def face_stride(code, size, mips):
    """Bytes from one face to the next (the face's mip chain padded to 128), or None for an unknown format code."""
    sizes = [mip_size(code, max(1, size >> level)) for level in range(mips)]
    if None in sizes:
        return None
    return (sum(sizes) + 0x7F) & ~0x7F


def cubemaps(main, pixels, scene, folder, props):
    """Write each cube's six top-mip faces as textures (Non-Color: alpha is a shared HDR exponent); returns count.

    A descriptor stride other than 0x20 is a ValueError; one cube that cannot be read is recorded and skipped.
    """
    if CUBES not in main.sections:
        return 0
    start, count, width = main.sections[CUBES]
    if width != 0x20:
        raise ValueError(f"Cubemap descriptor stride is {width:#x}; expected 0x20")
    written = 0
    for i in range(count):
        try:
            faces = cube(main, pixels, i, props)
        except (ValueError, *MALFORMED) as error:
            props[f"cubemap.{i}.error"] = reason(error)
            continue
        if faces is None:
            continue
        names = []
        for label, (kind, payload) in zip(FACES, faces):
            name = f"Cube_{i}_{label}"
            scene["textures"].append({"name": name, "path": folder.write(f"{name}.{kind}", payload),
                                      "colorspace": "Non-Color"})
            names.append(name)
        props[f"cubemap.{i}.faces"] = " ".join(names)
        written += 1
    return written


def cube(main, pixels, i, props):
    """The six decoded faces [(kind, bytes)] of cube i, or None when its format or location is not supported."""
    p = main.sections[CUBES][0] + 0x20 * i
    offset, mips, word = read(main.data, p, "IHH")
    size, other = read(main.data, p + 0x18, "HH")
    key = f"cubemap.{i}"
    props[f"{key}.entry"] = neutral.hexbytes(main.data[p:p + 0x20])
    if not word >> 2 & 1:
        raise ValueError(f"Cubemap {i} descriptor lacks the cube bit")
    if size != other or not 0 < size <= MAX_CUBE:
        raise ValueError(f"Cubemap {i} is not a square face ({size}x{other})")
    gcm, location, offset = (word >> 8) & ~0x40, word & 3, offset & 0x7FFFFFFF
    props[f"{key}.format"] = gcm
    stride = face_stride(gcm & 0x0F, size, max(1, mips))
    if stride is None:
        props[f"{key}.unsupported_format"] = gcm
        return None
    if location == 2:
        if RESIDENT not in main.sections:
            raise ValueError(f"Cubemap {i} is in main memory but section {RESIDENT:x} is missing")
        base, n, w = main.sections[RESIDENT]
        if offset + 6 * stride > n * w:
            raise ValueError(f"Cubemap {i} overruns section {RESIDENT:x}")
        data, at = main.data, base + offset
    elif location == 1:
        data, at = pixels, offset
    else:
        props[f"{key}.unsupported_location"] = location
        return None
    faces = []
    for face in range(len(FACES)):
        image = descriptor_image(data, at + face * stride, gcm, size, size)
        if image is None:
            props[f"{key}.unsupported_format"] = gcm
            return None
        faces.append(image)
    return faces
