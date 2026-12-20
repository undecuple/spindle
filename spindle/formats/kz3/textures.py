"""Texture payloads: the header, the top mip level (inline or in the .corestream) and a DDS file for Blender.

Texture payload (no reflected fields; checked on every texture of the Pyrrhus beach cores):
    u8 type (0 = 2D), u8 log2 width, u8 log2 height, u8 0, u8 mip count, u8 pixel format (EPixelFormat),
    u8 flag, u8 0, u8 1, u32 size of the whole mip chain, u32 0,
    then either the whole chain (largest level first), or, when the chain is larger than the inline part (the
    list-B allocation), a u32 offset into the file's .corestream where the levels that are not inline start,
    followed by the inline levels.
DXT data is in the usual block order (not swizzled), so it goes into a DDS file as it is.
"""
import struct

FORMATS = {20: (b"DXT1", 8, "S3TC1"), 21: (b"DXT3", 16, "S3TC3"), 22: (b"DXT5", 16, "S3TC5")}
FORMAT_NAMES = {5: "INTENSITY_8", 6: "RGBA_8888", 20: "S3TC1", 21: "S3TC3", 22: "S3TC5", 32: "RGBA_FLOAT_16"}


class TextureInfo:
    __slots__ = ("width", "height", "mips", "format", "flag", "streamed", "offset", "full", "kind")


def level_bytes(fmt, width, height):
    return max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * FORMATS[fmt][1]


def parse(blob, inline):
    """Read the header. Returns (TextureInfo, None) or (None, reason) for a payload this reader does not take."""
    if len(blob) < 17:
        return None, "short texture header"
    info = TextureInfo()
    info.kind, lw, lh, _, info.mips, info.format, info.flag = blob[0], blob[1], blob[2], blob[3], blob[4], blob[5], blob[6]
    info.full = int.from_bytes(blob[9:13], "big")
    if info.kind != 0:
        return None, f"texture type {info.kind} (not 2D)"
    if lw > 13 or lh > 13 or not 1 <= info.mips <= 14:
        return None, "texture size out of range"
    info.width, info.height = 1 << lw, 1 << lh
    if info.format not in FORMATS:
        return None, f"texture format {FORMAT_NAMES.get(info.format, info.format)}"
    chain = sum(level_bytes(info.format, max(1, info.width >> i), max(1, info.height >> i)) for i in range(info.mips))
    if chain != info.full:
        return None, "texture chain size differs from its header"
    if info.full == inline and len(blob) == 17 + inline:
        info.streamed, info.offset = False, 17
    elif info.full > inline and len(blob) == 21 + inline:
        info.streamed, info.offset = True, int.from_bytes(blob[17:21], "big")
        if info.full - inline < level_bytes(info.format, info.width, info.height):
            return None, "streamed texture without its top level"
    else:
        return None, "texture payload size differs from its header"
    return info, None


def top_level(info, blob, stream_data):
    """The bytes of the largest mip level. stream_data(offset, size) reads the .corestream."""
    size = level_bytes(info.format, info.width, info.height)
    if not info.streamed:
        return blob[info.offset:info.offset + size]
    return stream_data(info.offset, size)


def dds(info, pixels):
    """A DDS file holding one level of DXT data."""
    fourcc = FORMATS[info.format][0]
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000  # caps, height, width, pixel format, linear size
    header = struct.pack("<4sIIIIIII44x", b"DDS ", 124, flags, info.height, info.width, len(pixels), 0, 1)
    pixel_format = struct.pack("<II4s20x", 32, 0x4, fourcc)
    caps = struct.pack("<II12x", 0x1000, 0)
    return header + pixel_format + caps + bytes(pixels)
