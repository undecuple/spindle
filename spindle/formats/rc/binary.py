"""Big-endian reads, PSARC 1.2-1.4 archives and HD level sources for the R&C readers.

Adapted from rc-blender (commit 7854bda, rc_blender.py: read, Archive, source; ighw.py: entry_id). Reads only; nothing
here writes a file.
"""
import lzma
import re
import struct
import zlib
from pathlib import Path


def read(data, offset, fmt="I"):
    """Unpack big-endian values at offset. Raises struct.error past the end of data."""
    return struct.unpack_from(">" + fmt, data, offset)


class Archive:
    """Read only requested entries from a PSARC 1.2 or 1.3 (zlib) or 1.4 (lzma)."""

    def __init__(self, path):
        self.path = Path(path)
        with self.path.open("rb") as f:
            head = f.read(32)
            if len(head) != 32:
                raise ValueError("Truncated PSARC header")
            magic, version, codec, end, stride, count, block, _flags = read(head, 0, "4sI4s5I")
            if (magic, stride, block) != (b"PSAR", 30, 65536) or (version, codec) not in (
                    (65538, b"zlib"), (65539, b"zlib"), (65540, b"lzma")):
                raise ValueError("Unsupported PSARC layout")
            self.codec = codec
            if not 32 + count * stride <= end <= min(self.path.stat().st_size, 32 << 20):
                raise ValueError("Invalid archive directory")
            self.toc = f.read(end - 32)
        self.table = count * stride
        self.block_offsets = {}
        names = self.entry(0).decode("latin1").splitlines()
        if len(names) != count - 1:
            raise ValueError("Manifest count mismatch")
        self.names = names
        self.index = {}
        for i, name in enumerate(names, 1):
            match = re.search(
                r"(?:^|/)level(\d+)/(engine|vram|mobyload\d+|gameplay_mission_classes\[\d+\]|chunk\d+"
                r"|scene\[\d+\](?:_pal|_j)?/chunk\d+)\.ps3$", name.lower())
            if match or (match := re.search(r"(?:^|/)level(\d+)/(gameplay_mission_classes\[\d+\]\.vram)$",
                                            name.lower())):
                key = int(match[1]), match[2]
            else:
                continue
            if key in self.index:
                raise ValueError(f"Duplicate entry {key}")
            self.index[key] = i

    def entry(self, i, start=0, length_bytes=None):
        block, length, offset = read(self.toc, 30 * i + 16, "I5s5s")
        size = int.from_bytes(length, "big")
        stop = size if length_bytes is None else start + length_bytes
        if not 0 <= start <= stop <= size:
            raise ValueError("Archive range outside entry")
        if stop - start > 256 << 20:
            raise ValueError("Oversized scene entry")
        result = bytearray()
        with self.path.open("rb") as f:
            first = start // 65536
            offsets = self.block_offsets.setdefault(i, [int.from_bytes(offset, "big")])
            while len(offsets) <= first:
                stored = read(self.toc, self.table + 2 * (block + len(offsets) - 1), "H")[0] or 65536
                offsets.append(offsets[-1] + stored)
            f.seek(offsets[first])
            block += first
            pos = first * 65536
            while pos < stop:
                want = min(65536, size - pos)
                stored = read(self.toc, self.table + block * 2, "H")[0] or 65536
                data = f.read(stored)
                if len(data) != stored:
                    raise ValueError("Short archive read")
                try:
                    if stored != want and self.codec == b"zlib":
                        dec = zlib.decompressobj()
                        data = dec.decompress(data, want + 1)
                        if not dec.eof:
                            raise ValueError("Incomplete PSARC zlib block")
                    elif stored != want:
                        decoder = lzma.LZMADecompressor(lzma.FORMAT_ALONE, memlimit=64 << 20)
                        data = decoder.decompress(data, max_length=want + 1)
                        if not decoder.eof:
                            raise ValueError("Incomplete LZMA stream")
                except (zlib.error, lzma.LZMAError) as error:
                    # A damaged block is malformed input like a short one: a ValueError, which the readers report
                    # and the CLI answers with exit 2, not a codec error that escapes as a traceback.
                    raise ValueError(f"Corrupt PSARC {self.codec.decode()} block {block}: {error}") from None
                if len(data) != want:
                    raise ValueError("Bad archive block size")
                result.extend(data[max(0, start - pos):stop - pos])
                pos += want
                block += 1
        return result


def entry_id(archive, name):
    """The single archive entry whose file name is <name>.dat (later PS3 level caches)."""
    found = [i for i, path in enumerate(archive.names, 1) if path.lower().split("/")[-1] == name + ".dat"]
    if len(found) != 1:
        raise ValueError(f"Expected one {name}.dat in the level cache")
    return found[0]


def source(path):
    """HD source: PS3arc.psarc, or an extracted levelN folder (or a file in it). Returns (index, get).

    index maps (level, name) to an archive entry or a file; get(item) returns its bytes.
    """
    path = Path(path)
    if path.is_file() and path.name.lower() != "engine.ps3":
        arc = Archive(path)
        return arc.index, arc.entry
    folder = path.parent if path.is_file() else path
    match = re.fullmatch(r"level(\d+)", folder.name.lower())
    if not match:
        raise ValueError("Choose PS3arc.psarc or an extracted levelN folder")
    level = int(match[1])
    index = {}
    for item in hd_files(folder):
        key = item.relative_to(folder).with_suffix("").as_posix().lower()
        index[level, key + (".vram" if item.suffix == ".vram" else "")] = item
    return index, Path.read_bytes


HD_PATTERNS = ("*.ps3", "*.vram", "scene*/chunk*.ps3")


def hd_files(folder):
    """The files of an extracted HD levelN folder that source() reads: engine, vram, Moby packs and terrain chunks."""
    return sorted(item for pattern in HD_PATTERNS for item in Path(folder).glob(pattern))


def hd_folder(path):
    """The levelN folder when path is one (or its engine.ps3), as source() reads it; None for an archive."""
    path = Path(path)
    if path.is_dir():
        return path
    return path.parent if path.name.lower() == "engine.ps3" else None
