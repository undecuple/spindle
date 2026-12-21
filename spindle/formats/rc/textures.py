"""Texture decoding for the R&C readers, and the output folder decoded files go to.

Adapted from rc-blender (commit 7854bda): compressed_dds (rc_blender.py), morton_offsets and uncompressed (ighw.py).
DXT data is kept as is in a DDS container. Uncompressed swizzled formats are unswizzled to RGBA and written as PNG
(rc-blender wrote the same pixels as TGA).
"""
import os
import re
import struct
import tempfile
import zlib
from pathlib import Path

from ...core import files
from .binary import read

DXT = {134: b"DXT1", 135: b"DXT3", 136: b"DXT5"}


def dxt_size(fmt, w, h):
    return ((w + 3) // 4) * ((h + 3) // 4) * (8 if fmt == 134 else 16)


def compressed_dds(vram, off, fmt, w, h):
    """A DDS file around DXT1/3/5 blocks at vram[off:]. fmt is the HD code 134, 135 or 136."""
    if fmt not in DXT:
        raise ValueError(f"Unsupported compressed texture format {fmt}")
    length = dxt_size(fmt, w, h)
    if not length or off + length > len(vram):
        raise ValueError("Bad texture extent")
    header = struct.pack("<4s7I44xII4s20xI16x", b"DDS ", 124, 0x81007, h, w, length, 0, 1, 32, 4, DXT[fmt], 0x1000)
    return header + bytes(vram[off:off + length])


def morton_offsets(length, other, axis):
    result = [0]
    bit = 1
    while bit < length:
        shift = bit.bit_length() - 1
        mask = bit << min(shift + axis, other.bit_length() - 1)
        result.extend([value + mask for value in result])
        bit *= 2
    return result


def swizzled_rgba(pixels, off, fmt, w, h):
    """Unswizzle PS3 Morton-ordered texels to top-origin RGBA8 rows.

    fmt (later-game codes): 5 ARGB8, 11 two-channel 8-bit (R, G), 4 RGB565, 3 ARGB4444, 1 one-channel 8-bit (B8,
    written as grey with full alpha; ASSUMPTION: the channel is a plain value, as Insomniac_Blender's R8 decode).
    """
    if w * h > 16777216 or w & (w - 1) or h & (h - 1) or w < 1 or h < 1:
        raise ValueError("Unsupported swizzled dimensions")
    if fmt not in (1, 3, 4, 5, 11):
        raise ValueError(f"Unsupported swizzled format {fmt}")
    size = 4 if fmt == 5 else 1 if fmt == 1 else 2
    if off + w * h * size > len(pixels):
        raise ValueError("Bad texture extent")
    out = bytearray()
    xs = morton_offsets(w, h, 0)
    for y in morton_offsets(h, w, 1):
        for x in xs:
            i = off + (x | y) * size
            if fmt == 5:
                a, r, g, b = pixels[i:i + 4]
            elif fmt == 1:
                r = g = b = pixels[i]
                a = 255
            elif fmt == 11:
                r, g = pixels[i:i + 2]
                a, b = 255, 0
            elif fmt == 4:
                word = read(pixels, i, "H")[0]
                a, r, g, b = 255, ((word >> 11) * 255) // 31, ((word >> 5 & 63) * 255) // 63, (word & 31) * 255 // 31
            else:
                word = read(pixels, i, "H")[0]
                a, r, g, b = (((word >> n) & 15) * 17 for n in (12, 8, 4, 0))
            out.extend((r, g, b, a))
    return bytes(out)


def png(width, height, rgba):
    """Encode top-origin RGBA8 rows as a PNG file."""
    if len(rgba) != width * height * 4:
        raise ValueError("RGBA size does not match the dimensions")
    stride = width * 4
    rows = b"".join(b"\x00" + rgba[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def source_tag(*parts):
    """A file-name-safe tag for one source (game and level), prefixed to every texture file it writes."""
    return "_".join(re.sub(r"[^A-Za-z0-9]+", "_", str(x)).strip("_") for x in parts if str(x)) or "source"


class TextureFolder:
    """Where a reader writes decoded textures. Never in or above the player's input folder.

    folder: the texture_dir option, or None for a new temporary folder (kept: Blender loads from it after the reader
    returns). tag names the source (game and level, see source_tag) and prefixes every file name, so several levels
    can share one folder. Files are created once (core files.write_once); an existing file with other bytes is an
    error, never overwritten.

    The folder's path is machine-local: readers keep it out of the scene's properties (it would reach the glTF extras
    and make two conversions of one source differ); only each texture's own path, which the build loads, names it.

    A texture_dir is refused when it is the input's folder, inside it, or one of its ancestors. For an extracted HD
    levelN folder the guarded folder is the one holding the levelN folders (the extracted dump), so a sibling of the
    level is refused too.
    """

    def __init__(self, folder, input_path, tag):
        source = Path(input_path).resolve()
        source_dir = source if source.is_dir() else source.parent
        guarded = source_dir.parent if re.fullmatch(r"level\d+", source_dir.name.lower()) else source_dir
        self.tag = source_tag(tag)
        if folder:
            self.path = Path(folder).resolve()
            if self.path == guarded or guarded in self.path.parents or self.path in source_dir.parents:
                raise ValueError("texture_dir must not be the folder of the player's input, inside it or above it")
            self.path.mkdir(parents=True, exist_ok=True)
        else:
            # A new, empty folder: it cannot hold the player's files.
            self.path = Path(tempfile.mkdtemp(prefix="ps3bt-rc-textures-"))

    def write(self, name, data):
        """Write data as <tag>_<name> (name: a plain file name) and return its absolute path as a string."""
        if os.sep in name or (os.altsep and os.altsep in name) or name in ("", ".", ".."):
            raise ValueError(f"Bad texture file name {name!r}")
        path = self.path / f"{self.tag}_{name}"
        try:
            files.write_once(str(path), data)
        except files.Conflict:
            raise ValueError(f"texture file {path.name} already exists in texture_dir with other contents "
                             "(another copy of this level?); choose another texture_dir") from None
        return str(path)
