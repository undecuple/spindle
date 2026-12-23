"""Where a KZ3 level's files come from: the game's own PSARC archive, or .core files extracted from it.

Either way the reader only reads: the archive (or the named .core files and their own .corestream companions).

PSARC (big-endian): 32-byte header ("PSAR", u16 major, u16 minor, compression "zlib", u32 TOC length, u32 entry
size (30), u32 entry count, u32 block size, u32 flags), TOC entries (md5[16], u32 first block, u40 size, u40 offset),
then the block-size table, each ceil(log256(block size)) bytes wide (0 = a full stored block). Entry 0 is the
manifest: one path per line for entries 1..n. An encrypted TOC (flag 4) is refused: Spindle never decrypts.
"""
import os
import zlib

from .rttibin import FormatError


class Psarc:
    def __init__(self, path):
        self.path = path
        self.f = open(path, "rb")
        try:
            self.size = os.fstat(self.f.fileno()).st_size
            head = self.f.read(32)
            if len(head) != 32 or head[:4] != b"PSAR":
                raise FormatError(f"{path}: not a PSARC archive")
            self.comp = head[8:12]
            toc_len, entry_size, count, self.block_size, flags = (int.from_bytes(head[i:i + 4], "big")
                                                                  for i in range(12, 32, 4))
            if flags & 4:
                raise FormatError(f"{path}: the archive's table of contents is encrypted; Spindle never decrypts")
            if self.comp != b"zlib":
                raise FormatError(f"{path}: compression {self.comp!r} is not supported (zlib only)")
            if entry_size != 30 or not 0 < count < 1_000_000 or toc_len < 32 + count * 30 or self.block_size < 2:
                raise FormatError(f"{path}: unexpected PSARC table of contents")
            if toc_len > self.size:  # before the read, which allocates all it asks for: up to 4 GB
                raise FormatError(f"{path}: the table of contents runs past the end")
            toc = self.f.read(toc_len - 32)
            self.entries = []
            for i in range(count):
                e = toc[i * 30:(i + 1) * 30]
                self.entries.append((int.from_bytes(e[16:20], "big"), int.from_bytes(e[20:25], "big"),
                                     int.from_bytes(e[25:30], "big")))
            width = 1
            while 256 ** width < self.block_size:
                width += 1
            table = toc[count * 30:]
            self.blocks = [int.from_bytes(table[j:j + width], "big") for j in range(0, len(table) - width + 1, width)]
            self.names = [""] + self.read(0).decode("utf-8", "replace").split("\n")
            self.lower = {}
            for i, name in enumerate(self.names):
                self.lower.setdefault(name.lower(), i)
        except BaseException:
            self.f.close()
            raise

    def close(self):
        self.f.close()

    def read(self, index):
        if index >= len(self.entries):
            raise FormatError(f"{self.path}: the manifest names more files than the archive has")
        block, size, offset = self.entries[index]
        out = bytearray()
        self.f.seek(offset)
        while len(out) < size:
            if block >= len(self.blocks):
                raise FormatError(f"{self.path}: entry {index} runs past the block table")
            stored = self.blocks[block] or self.block_size
            offset += stored
            if offset > self.size:  # before the read, as for the table of contents
                raise FormatError(f"{self.path}: entry {index} runs past the end of the archive")
            data = self.f.read(stored)
            want = min(self.block_size, size - len(out))
            if stored != want:  # compressed; a block stored as it is has exactly the length wanted
                unpack = zlib.decompressobj()
                try:
                    data = unpack.decompress(data, want + 1)
                except zlib.error as error:
                    raise FormatError(f"{self.path}: entry {index}: damaged block {block}: {error}") from None
                if not unpack.eof or len(data) != want:
                    raise FormatError(f"{self.path}: entry {index}: damaged block {block}: it doesn't hold {want} "
                                      "bytes")
            out += data
            block += 1
        return bytes(out)

    def find(self, name):
        """The index of an entry by its path (case-insensitive, with or without the leading folder)."""
        key = name.lower().lstrip("/")
        if key in self.lower:
            return self.lower[key]
        hits = [i for low, i in self.lower.items() if low.endswith("/" + key)]
        if len(hits) != 1:
            raise FormatError(f"{self.path}: {'no' if not hits else len(hits)} entries named {name!r}")
        return hits[0]


class ArchiveSource:
    """Files read from the game's PSARC archive by entry name."""

    def __init__(self, path):
        self.archive = Psarc(path)
        self.label = os.path.basename(path)

    def close(self):
        self.archive.close()

    def core(self, name):
        index = self.archive.find(name)
        return self.archive.names[index], self.archive.read(index)

    def stream(self, name):
        """The .corestream companion of a core, or None."""
        try:
            index = self.archive.find(name + "stream")
        except FormatError:
            return None
        return self.archive.read(index)


class FileSource:
    """Extracted .core files on disk. A core's streamed data is the file of the same name ending in .corestream."""

    def __init__(self, path):
        self.label = os.path.basename(path)

    def close(self):
        pass

    def core(self, path):
        with open(path, "rb") as stream:
            return os.path.basename(path), stream.read()

    def stream(self, path):
        stem = os.path.splitext(path)[0]
        for ext in (".corestream", ".CoreStream", ".CORESTREAM"):
            if os.path.isfile(stem + ext):
                with open(stem + ext, "rb") as stream:
                    return stream.read()
        return None
