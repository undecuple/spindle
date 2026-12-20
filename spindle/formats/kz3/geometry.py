"""Vertex and index arrays (the binary payloads of VertexArrayResource and IndexArrayResource).

VertexArrayResource payload (big-endian, from offset 0 of the payload):
    u32 vertex count n, u32 stream count, per stream: u32 flags, u32 stride, u32 element count, elements of 8 bytes
    (u32 semantic, u8 offset, u8 storage, u8 components, u8 slot); then either every stream's n x stride bytes back
    to back, or (streamed arrays) one u32: the offset of that data in the file's .corestream.
IndexArrayResource payload: padding to a 4-byte file offset, u32 count, u32 topology (1, or 0x81), u32 index size
    (2), then count big-endian u16 indices.

Semantics and storage codes as seen on the disc (checked on the Pyrrhus beach cores: normals agree with the face
normals; ranges are recorded in docs/formats-kz3.md):
    semantic 0 position, 4 tangent, 5 binormal, 6 normal, 7 colour, 8 texture coordinates
    storage 1 s16 normalised, 2 f32, 3 f16, 4 u8 normalised, 6 packed 11:11:10 signed normalised (one u32)
"""
import math
import struct

from .rttibin import FormatError

POSITION, TANGENT, BINORMAL, NORMAL, COLOR, UV = 0, 4, 5, 6, 7, 8
STORAGE = {1: (">h", 2), 2: (">f", 4), 3: (">e", 2), 4: (">B", 1)}  # storage -> element format, element bytes
PACKED = 6


def _dec3n(word):
    """Packed 11:11:10 signed normalised (x in bits 0-10, y in 11-21, z in 22-31)."""
    def field(value, bits):
        sign = 1 << (bits - 1)
        value &= (1 << bits) - 1
        return max(-1.0, ((value - (1 << bits)) if value & sign else value) / (sign - 1))
    return field(word, 11), field(word >> 11, 11), field(word >> 22, 10)


class VertexArray:
    """A decoded vertex array: count, and attributes {semantic: [tuple per vertex]}."""

    def __init__(self, count, attributes, layout):
        self.count, self.attributes, self.layout = count, attributes, layout


def _element_bytes(storage, components):
    if storage == PACKED:
        if components != 1:
            raise FormatError(f"packed element with {components} components")
        return 4
    if storage not in STORAGE:
        raise FormatError(f"unknown vertex storage {storage}")
    return STORAGE[storage][1] * components


def vertex_layout(blob):
    """Parse the header. Returns (count, streams, header end); streams = [(flags, stride, [elements])]."""
    if len(blob) < 8:
        raise FormatError("vertex array payload shorter than its header")
    count, nstreams = struct.unpack_from(">II", blob)
    if nstreams > 16:
        raise FormatError(f"vertex array with {nstreams} streams")
    cursor = 8
    streams = []
    for _ in range(nstreams):
        if cursor + 12 > len(blob):
            raise FormatError("vertex stream header runs past the payload")
        flags, stride, nelem = struct.unpack_from(">III", blob, cursor)
        cursor += 12
        if nelem > 32 or cursor + 8 * nelem > len(blob):
            raise FormatError("vertex elements run past the payload")
        elements = [struct.unpack_from(">IBBBB", blob, cursor + 8 * k) for k in range(nelem)]
        cursor += 8 * nelem
        for semantic, offset, storage, components, _ in elements:
            if offset + _element_bytes(storage, components) > stride:
                raise FormatError(f"vertex element {semantic} runs past its stride {stride}")
        streams.append((flags, stride, elements))
    return count, streams, cursor


def decode_vertices(blob, stream_data=None):
    """Decode every element of a vertex array. stream_data(offset, size) returns bytes of the .corestream for
    streamed arrays. Raises FormatError when the payload and the header disagree."""
    count, streams, cursor = vertex_layout(blob)
    total = sum(stride * count for _, stride, _ in streams)
    if cursor + total == len(blob):
        data, base = blob, cursor
    elif cursor + 4 == len(blob) and total:
        offset, = struct.unpack_from(">I", blob, cursor)
        if stream_data is None:
            raise FormatError("streamed vertex array but no .corestream")
        data, base = stream_data(offset, total), 0
        if len(data) != total:
            raise FormatError(f"streamed vertex data at {offset:#x} is short")
    else:
        raise FormatError(f"vertex array payload is {len(blob)} bytes, its header describes {cursor + total}")
    attributes, layout = {}, []
    for _, stride, elements in streams:
        for semantic, offset, storage, components, _ in elements:
            if semantic in attributes:
                raise FormatError(f"vertex semantic {semantic} given twice")
            start = base + offset
            if storage == PACKED:
                words = [struct.unpack_from(">I", data, start + stride * i)[0] for i in range(count)]
                values = [_dec3n(w) for w in words]
            else:
                fmt = ">" + STORAGE[storage][0][1] * components
                values = [struct.unpack_from(fmt, data, start + stride * i) for i in range(count)]
                if storage == 1:
                    values = [tuple(max(-1.0, v / 32767) for v in row) for row in values]
                elif storage == 4:
                    values = [tuple(v / 255 for v in row) for row in values]
            attributes[semantic] = values
            layout.append((semantic, storage, components))
        base += stride * count
    return VertexArray(count, attributes, layout)


FLAG = 0x80  # set on the topology of some index arrays; ASSUMPTION: it does not change the layout (below)


def decode_indices(blob, file_offset_end):
    """(u16 indices, flag) of an index array. file_offset_end is the file offset where the payload ends (its start
    is padded to a 4-byte file offset). Topology 0x81 (flag 0x80) occurs in some cores, on a quarter to a third of
    the arrays of the two cores checked. Read as triangle lists, their faces agree with the vertex normals as often
    as those of topology 1 (94 % against 91 %), and their indices fill the payload exactly. So they are read the
    same way, and counted."""
    pad = (len(blob) - file_offset_end) % 4
    if len(blob) < pad + 12:
        raise FormatError("index array payload shorter than its header")
    count, topology, width = struct.unpack_from(">III", blob, pad)
    if (topology & ~FLAG, width) != (1, 2):
        raise FormatError(f"index array with topology {topology} and index size {width} (expected 1 or 0x81, and 2)")
    if pad + 12 + 2 * count > len(blob):
        raise FormatError(f"index array of {count} indices runs past its payload")
    return struct.unpack_from(f">{count}H", blob, pad + 12), topology & FLAG


def finite(values):
    return all(math.isfinite(v) for row in values for v in row)
