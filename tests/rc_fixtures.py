"""Small writers for synthetic R&C test inputs: blobs, PSARC archives, IGHW resources, DXT blocks.

Everything is generated here from numbers in the tests. No game data. Standard library only.
"""
import lzma
import struct
import zlib


class Blob:
    """A big-endian byte buffer with a reserved header and an aligned allocator."""

    def __init__(self, header=0x100):
        self.data = bytearray(header)

    def put(self, payload, align=16):
        while len(self.data) % align:
            self.data.append(0)
        offset = len(self.data)
        self.data.extend(payload)
        return offset

    def pack(self, offset, fmt, *values):
        struct.pack_into(">" + fmt, self.data, offset, *values)

    def bytes(self):
        return bytes(self.data)


def pack(fmt, *values):
    return struct.pack(">" + fmt, *values)


def packs(fmt, rows):
    return b"".join(struct.pack(">" + fmt, *row) for row in rows)


def dxt1_block(seed):
    """One 4x4 DXT1 block with two generated 565 colours."""
    return struct.pack("<HHI", 0xF800 ^ seed, 0x001F ^ seed, 0x1B1B1B1B)


def psarc(path, entries, codec="zlib", compress=True):
    """Write a PSARC (1.3 zlib or 1.4 lzma) holding [(name, bytes)] with a manifest entry first."""
    names = "\n".join(name for name, _ in entries).encode("latin1")
    files = [names] + [data for _, data in entries]
    sizes, blocks, rows = [], [], []
    for data in files:
        rows.append(len(sizes))
        for pos in range(0, max(len(data), 1), 65536):
            raw = bytes(data[pos:pos + 65536])
            if compress and raw:
                if codec == "zlib":
                    packed = zlib.compress(raw)
                else:
                    packed = lzma.compress(raw, format=lzma.FORMAT_ALONE)
                if len(packed) >= len(raw):
                    packed = raw
            else:
                packed = raw
            sizes.append(len(packed) % 65536)
            blocks.append(packed)
    count = len(files)
    end = 32 + 30 * count + 2 * len(sizes)
    offsets, pos, b = [], end, 0
    for i, data in enumerate(files):
        offsets.append(pos)
        n = max(1, -(-len(data) // 65536))
        pos += sum(len(x) for x in blocks[b:b + n])
        b += n
    toc = b"".join(bytes(16) + struct.pack(">I", rows[i]) + len(files[i]).to_bytes(5, "big")
                   + offsets[i].to_bytes(5, "big") for i in range(count))
    toc += b"".join(struct.pack(">H", s) for s in sizes)
    version = 65540 if codec == "lzma" else 65539
    header = struct.pack(">4sI4s5I", b"PSAR", version, codec.encode(), end, 30, count, 65536, 2)
    with open(path, "wb") as stream:
        stream.write(header + toc + b"".join(blocks))
    return path


def corrupt_blocks(path):
    """Overwrite 8 bytes inside every compressed one-block entry after the manifest of a PSARC that psarc() wrote, so
    the codec refuses the block; returns how many blocks were damaged."""
    with open(path, "rb") as stream:
        data = bytearray(stream.read())
    _, _, _, _, stride, count, block, _ = struct.unpack_from(">4sI4s5I", data, 0)
    table = 32 + count * stride
    damaged = 0
    for i in range(1, count):
        row = 32 + i * stride
        first = struct.unpack_from(">I", data, row + 16)[0]
        size = int.from_bytes(data[row + 20:row + 25], "big")
        offset = int.from_bytes(data[row + 25:row + 30], "big")
        stored = struct.unpack_from(">H", data, table + 2 * first)[0]
        if size <= block and 16 <= stored != size:
            data[offset + 8:offset + 16] = b"\xff" * 8
            damaged += 1
    with open(path, "wb") as stream:
        stream.write(data)
    return damaged

def ighw(sections, extra=b""):
    """An IGHW 1.1 resource. sections: [(kind, payload, count, width)]; returns (bytes, {kind: offset}).

    count * width must not exceed the payload. Use count 1 and width = len(payload) for byte-span sections.
    """
    head = 32 + 16 * len(sections)
    data = bytearray(head)
    struct.pack_into(">4sII", data, 0, b"IGHW", 65537, len(sections))
    where = {}
    for i, (kind, payload, count, width) in enumerate(sections):
        while len(data) % 16:
            data.append(0)
        where[kind] = len(data)
        struct.pack_into(">4I", data, 32 + 16 * i, kind, len(data), count, width)
        data.extend(payload)
    data.extend(extra)
    return bytes(data), where


def ighw_with(build):
    """Build an IGHW whose payloads hold offsets into itself: build(base_of) -> sections, called twice."""
    sections = build(lambda kind: 0)
    _, where = ighw(sections)
    return ighw(build(lambda kind: where[kind]))
