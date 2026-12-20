"""A synthetic scene in the neutral schema, plus a tiny PNG texture. No game data. Standard library only."""
import json
import math
import os
import struct
import zlib

from_up = "Y"  # the fixture is authored Y-up, like most PS3 formats, to exercise the axis conversion


def png(path, width=8, height=8):
    """Write a 2-colour checker PNG (RGBA, 8-bit)."""
    rows = b""
    for y in range(height):
        row = b"\x00"
        for x in range(width):
            row += bytes((230, 120, 40, 255) if (x // 2 + y // 2) % 2 else (40, 160, 230, 255))
        rows += row

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    with open(path, "wb") as stream:
        stream.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def box(size=1.0):
    """A unit box, Y-up, with per-face corners (24 vertices) so normals and UVs are per face."""
    h = size / 2
    sides = [((1, 0, 0), (0, 0, -1), (0, 1, 0)), ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
             ((0, 1, 0), (1, 0, 0), (0, 0, -1)), ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
             ((0, 0, 1), (1, 0, 0), (0, 1, 0)), ((0, 0, -1), (-1, 0, 0), (0, 1, 0))]
    positions, normals, uvs, faces = [], [], [], []
    for n, u, v in sides:
        base = len(positions)
        for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            positions.append([h * (n[i] + su * u[i] + sv * v[i]) for i in range(3)])
            normals.append(list(n))
            uvs.append([(su + 1) / 2, (sv + 1) / 2])
        faces.append([base, base + 1, base + 2, base + 3])
    return positions, normals, uvs, faces


def column(segments=4, height=2.0, radius=0.2):
    """A 4-sided column along +Y in `segments` rings, skinned to a 3-bone chain."""
    positions, faces, joints, weights = [], [], [], []
    for ring in range(segments + 1):
        y = height * ring / segments
        for k in range(4):
            a = math.pi / 2 * k
            positions.append([radius * math.cos(a), y, radius * math.sin(a)])
            t = y / height * 2  # 0..2 along the chain
            lower = min(int(t), 1)
            frac = t - lower
            joints.append([lower, lower + 1])
            weights.append([1 - frac, frac])
    for ring in range(segments):
        for k in range(4):
            a, b = ring * 4 + k, ring * 4 + (k + 1) % 4
            faces.append([a, b, b + 4, a + 4])
    return positions, faces, joints, weights


def translation(x, y, z):
    return [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z], [0, 0, 0, 1]]


def scene():
    positions, normals, uvs, faces = box()
    col_pos, col_faces, joints, weights = column()
    raw_weights = [[w * 0.8 for w in ws] for ws in weights]  # unnormalised source weights (sum 0.8)
    half = [math.cos(math.pi / 8), 0, 0, math.sin(math.pi / 8)]  # 45 degrees about Z, in w, x, y, z
    uvs2 = [[u * 2, v * 2] for u, v in uvs]
    return {
        "schema": "spindle/scene", "version": 1, "name": "synthetic",
        "units": {"up": from_up, "scale": 1.0},
        "textures": [{"name": "checker", "path": "checker.png", "colorspace": "sRGB"},
                     {"name": "detail", "path": "detail.png", "colorspace": "sRGB"}],
        "materials": [
            {"name": "checker", "base_color": [1, 1, 1, 1], "base_color_texture": 0, "roughness": 0.6,
             "textures": [{"texture": 1, "role": "emission", "uv": 1, "wrap_s": "REPEAT", "wrap_t": "MIRROR",
                           "filter": "NEAREST", "name": "glow map", "source": {"wrap_s": 1, "wrap_t": 2}},
                          {"texture": 1, "role": "occlusion", "name": "ao"}]},
            {"name": "red", "base_color": [0.8, 0.1, 0.1, 1], "metallic": 0.0, "roughness": 0.4,
             "properties": {"shader_id": 7}},
            {"name": "cutout", "base_color": [0.1, 0.8, 0.2, 1], "base_color_texture": 0,
             "alpha_mode": "CLIP", "alpha_cutoff": 0.4, "double_sided": True},
            {"name": "cutout_gt", "base_color": [1, 1, 1, 1], "alpha_mode": "CLIP", "alpha_cutoff": 0.4,
             "alpha_compare": "GREATER",
             "textures": [{"texture": 0, "role": "base_color", "wrap_s": "CLAMP", "wrap_t": "CLAMP",
                           "source": {"wrap_s": 0, "wrap_t": 0}}]},
            {"name": "glow", "base_color": [1, 0.6, 0.2, 0.5], "alpha_mode": "BLEND", "depth_write": False,
             "blend": {"mode": "ADD", "src": "ONE", "dst": "ONE", "equation": "ADD",
                       "raw": {"src": 1, "dst": 1, "equation": 32774}}},
        ],
        "meshes": [
            {"name": "crate", "positions": positions, "faces": faces, "normals": normals, "uvs": [uvs, uvs2],
             "colors": [[0.5, 0.5, 0.5, 1]] * len(positions), "color_space": "sRGB", "color_scale": 2.0,
             "face_materials": [0, 0, 3, 4, 1, 2], "properties": {"source_offset": 4096}},
            {"name": "column", "positions": col_pos, "faces": col_faces, "face_materials": [1] * len(col_faces),
             "skin": {"skeleton": 0, "joints": joints, "weights": raw_weights, "normalize": False}},
        ],
        "skeletons": [{"name": "chain", "bones": [
            {"name": "root", "parent": None, "matrix": translation(0, 0, 0), "length": 1.0},
            {"name": "mid", "parent": 0, "matrix": translation(0, 1, 0), "length": 1.0},
            {"name": "tip", "parent": 1, "matrix": translation(0, 2, 0), "length": 0.5},
        ]}],
        "animations": [
            {"name": "sway", "skeleton": 0, "fps": 30, "tracks": [
                {"bone": "mid", "frames": [1, 15, 30], "rotation": [[1, 0, 0, 0], half, [1, 0, 0, 0]]},
                {"bone": "tip", "frames": [1, 30], "scale": [[1, 1, 1], [1.5, 1.5, 1.5]]}]},
            {"name": "lift", "skeleton": 0, "fps": 30, "tracks": [
                {"bone": "root", "frames": [1, 20], "location": [[0, 0, 0], [0, 0.5, 0]]}]},
            {"name": "cam_move", "object": 5, "fps": 30, "tracks": [
                {"frames": [1, 40], "location": [[0, 1.5, 6], [2, 1.5, 5]]}]},
        ],
        "objects": [
            {"name": "crate.0", "mesh": 0, "translation": [-2, 0.5, 0], "properties": {"kind": "crate", "id": 0}},
            {"name": "crate.1", "mesh": 0, "translation": [0, 0.5, -2], "rotation": half,
             "colors": [[0.25, 0.5, 1.0, 1.0]] * len(positions)},
            {"name": "crate.2", "mesh": 0, "translation": [2, 0.5, 0], "scale": [0.5, 0.5, 0.5],
             "colors": [[1.0, 0.0, 0.0, 1.0]] * len(positions), "instance_colors": "copy"},
            {"name": "rig", "skeleton": 0, "translation": [0, 0, 1]},
            {"name": "column", "mesh": 1, "armature": 3},
            {"name": "cam", "camera": {"yfov": 0.8, "znear": 0.05, "zfar": 200.0}, "translation": [0, 1.5, 6],
             "properties": {"source_offset": 8192}},
        ],
    }


def write(folder):
    os.makedirs(folder, exist_ok=True)
    png(os.path.join(folder, "checker.png"))
    png(os.path.join(folder, "detail.png"))
    path = os.path.join(folder, "scene.json")
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(scene(), stream, indent=1)
    return path


if __name__ == "__main__":
    import sys
    print(write(sys.argv[1]))
