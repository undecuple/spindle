# Ported from Insomniac_Blender (Insomniac Asset IO), https://github.com/Tzeentchnet/Insomniac_Blender,
# release 0.7.9 (commit 8e44152): insomniac_asset_io/games/resistance_2/animations.py (the Tools of
# Destruction profile of _read_header, _read_control, _effective_header and _decode_clip) and
# insomniac_asset_io/games/ratchet_tod/reader.py (read_moby's inline animation table, read_animations).
# Copyright (C) Insomniac Asset IO contributors.
# SPDX-License-Identifier: GPL-3.0-or-later
# Insomniac Asset IO is free software licensed under the GNU General Public License, version 3 or (at your option)
# any later version. The original files carry no per-file header; these lines restate the project's own licence
# statement (its LICENSE file and blender_manifest.toml).
#
# Changes for Spindle: standard library only (no numpy); only the Tools of Destruction profile is kept (no Resistance
# overlays, frame maps or resampling); the clips are returned as the neutral scene's skeleton animations, with pose
# values in each bone's rest frame (what the core keys), and the raw header values kept for the armature's
# properties. Malformed data raises ValueError.
"""Tools of Destruction inline Moby animations (main.dat), decoded for rc.actor. See docs/formats-rc.md.

A Moby record (0xD100, stride 0xC0) holds the animation count at +0x16 and a table of absolute main.dat pointers at
+0x24. Each points to a 0x3A-byte clip header; the clip's control block gives reference values and track masks, and
its frames hold 16-bit tracks followed by 8-bit delta tracks. Tools of Destruction rules (Insomniac_Blender):
- an 8-bit frame value is shifted left by two and added to its 16-bit track base with 16-bit wrapping;
- frame strides are rounded up to 16 bytes;
- with no 8-bit tracks and the minimum aligned stride, stored records are (filler, real) pairs: decoding starts at
  the second record, with the stride doubled and the frame count and rate halved.
"""
import math
import struct

from . import neutral
from .binary import read

HEADER_SIZE = 0x3A
MAX_ANIMATIONS = 4096
MAX_FRAMES = 1 << 16
ROTATION, SCALE, POSITION = 0, 1, 2


def _pad(value, alignment):
    return (value + alignment - 1) & ~(alignment - 1)


def _wrap_i16(base, delta):
    return ((base + delta + 0x8000) & 0xFFFF) - 0x8000


def recover_shift(raw):
    """A quantisation shift (skeleton +0x10, +0x12); some records hold it byte-swapped."""
    if raw <= 15:
        return raw
    swapped = ((raw & 0xFF) << 8) | (raw >> 8)
    return swapped if swapped <= 15 else swapped & 0x1F


def quantization_scale(shift):
    return 1.0 / 32768.0 if shift < 0 or shift >= 15 else 1.0 / float(0x8000 >> shift)


def cstring(data, offset, limit=256):
    end = bytes(data[offset:offset + limit]).find(b"\0")
    if end < 0:
        raise ValueError(f"Unterminated name at {offset:#x}")
    text = bytes(data[offset:offset + end]).decode("latin1")
    if not text.isprintable():
        raise ValueError(f"Name at {offset:#x} is not printable")
    return text


def mask(raw):
    """(bone, component, kind) of a 16-bit track mask; the marker (low two bits) must be 2."""
    kind, component, bone = (raw >> 4) & 3, (raw >> 2) & 3, (raw >> 6) & 0x3FF
    if raw & 3 != 2:
        raise ValueError(f"Track mask {raw:#06x} has marker {raw & 3}")
    if kind == 3:
        raise ValueError(f"Track mask {raw:#06x} has an unknown kind")
    if component >= (4 if kind == ROTATION else 3):
        raise ValueError(f"Track mask {raw:#06x} has component {component}")
    return bone, component, kind


def header(data, offset):
    """The clip header as a dict (raw values; frame_stride already padded as stored)."""
    flags, bones, frames = read(data, offset + 2, "3H")
    name_offset, frame_map = read(data, offset + 8, "2I")
    speed, rate = read(data, offset + 0x14, "2f")
    control, frames_offset = read(data, offset + 0x20, "2I")
    raw_stride, refs, t16, t8 = read(data, offset + 0x32, "4H")
    return {"index": read(data, offset, "H")[0], "flags": flags, "bones": bones, "frames": frames,
            "name": cstring(data, name_offset) if name_offset else "", "frame_map": frame_map, "speed": speed,
            "rate": rate, "control": control, "frames_offset": frames_offset, "raw_stride": raw_stride,
            "stride": raw_stride if flags & 4 else _pad(raw_stride, 0x80), "refs": refs, "t16": t16, "t8": t8}


def effective(head):
    """Apply the Tools of Destruction stride rules; returns (header copy, pair_frames)."""
    head = dict(head)
    disk = _pad(head["stride"], 16)
    minimum = _pad(_pad(head["t16"] * 2, 16) + head["t8"], 16)
    if head["t8"] == 0 and head["frames"] > 1 and disk == minimum:
        head.update(frames=head["frames"] // 2, rate=head["rate"] * 0.5, frames_offset=head["frames_offset"] + disk,
                    stride=disk * 2)
        return head, True
    head["stride"] = disk
    return head, False


def control(data, head, bones):
    """Reference rotations (int16 x4 per bone), reference values and the three mask lists, 8-bit bases, blend bytes."""
    if not head["control"]:
        return [(0, 0, 0, 32767)] * bones, [], [], [], [], [], [1] * bones
    base, refs, t16, t8 = head["control"], head["refs"], head["t16"], head["t8"]
    values_at = _pad(bones * 8, 16)
    ref_masks_at = _pad(values_at + refs * 2, 16)
    t16_masks_at = _pad(ref_masks_at + refs * 2, 16)
    t8_masks_at = _pad(t16_masks_at + t16 * 2, 16)
    t8_bases_at = _pad(t8_masks_at + t8 * 2, 16)
    blend_at = _pad(t8_bases_at + t8 * 2, 16)
    rotations = [read(data, base + 8 * j, "4h") for j in range(bones)]
    values = read(data, base + values_at, f"{refs}h")
    ref_masks = [mask(m) for m in read(data, base + ref_masks_at, f"{refs}H")]
    masks16 = [mask(m) for m in read(data, base + t16_masks_at, f"{t16}H")]
    masks8 = [mask(m) for m in read(data, base + t8_masks_at, f"{t8}H")]
    bases8 = read(data, base + t8_bases_at, f"{t8}h")
    blend = read(data, base + blend_at, f"{bones}B")
    for bone, _, _ in ref_masks + masks16 + masks8:
        if bone >= bones:
            raise ValueError(f"Track mask names bone {bone}; the control has {bones} bones")
    return rotations, values, ref_masks, masks16, masks8, bases8, blend


def quat_xyzw(m):
    """Unit quaternion (x, y, z, w) of the rotation part of a 4x4 (columns normalised first)."""
    cols = [[m[r][c] for r in range(3)] for c in range(3)]
    scale = [math.sqrt(sum(x * x for x in col)) or 1.0 for col in cols]
    r = [[cols[c][row] / scale[c] for c in range(3)] for row in range(3)]
    w, x, y, z = neutral.quaternion(r)
    return [x, y, z, w]


def quat_multiply(left, right):
    lx, ly, lz, lw = left
    rx, ry, rz, rw = right
    q = [lw * rx + lx * rw + ly * rz - lz * ry, lw * ry - lx * rz + ly * rw + lz * rx,
         lw * rz + lx * ry - ly * rx + lz * rw, lw * rw - lx * rx - ly * ry - lz * rz]
    n = math.sqrt(sum(v * v for v in q))
    return [v / n for v in q] if n > 1e-12 else [0.0, 0.0, 0.0, 1.0]


def bind_local(worlds, inverses, parents):
    """Each bone's bind relative to its parent (inverse bind of the parent times the bone's world bind)."""
    out = []
    for j, world in enumerate(worlds):
        p = parents[j]
        out.append(neutral.matmul(inverses[p], world) if p is not None else world)
    return out


def decode_clip(data, head, locals_, shifts):
    """Local (translation, rotation xyzw, scale) per frame and bone, as Insomniac_Blender's Tools of Destruction
    profile computes them. locals_: each bone's bind relative to its parent (4x4, column vectors).

    Returns (frames, animated bones, header used, pair_frames).
    """
    head, pairs = effective(head)
    count, bones = head["frames"], len(locals_)
    additive = bool(head["flags"] & 2)
    if count <= 0 or count > MAX_FRAMES:
        raise ValueError(f"Animation {head['name']!r} has {count} frames")
    if (head["bones"] > bones) if additive else (head["bones"] != bones):
        raise ValueError(f"Animation {head['name']!r} has {head['bones']} bones; the skeleton has {bones}")
    # Additive headers store a layer subset count; their control arrays use the whole skeleton.
    rotations, values, ref_masks, masks16, masks8, bases8, blend = control(data, head, bones if additive else
                                                                          head["bones"])
    bind_t = [[m[0][3], m[1][3], m[2][3]] for m in locals_]
    bind_s = [[math.sqrt(sum(m[r][c] ** 2 for r in range(3))) or 1.0 for c in range(3)] for m in locals_]
    bind_q = [quat_xyzw(m) for m in locals_]
    reference = [list(rotations[j]) if j < len(rotations) else [0, 0, 0, 32767] for j in range(bones)]
    rot = [[list(reference[j]) for j in range(bones)] for _ in range(count)]
    touched = [False] * bones
    pos = [[[0, 0, 0] for _ in range(bones)] for _ in range(count)]
    pos_set = [[[False] * 3 for _ in range(bones)] for _ in range(count)]
    scl = [[[0, 0, 0] for _ in range(bones)] for _ in range(count)]
    scl_set = [[[False] * 3 for _ in range(bones)] for _ in range(count)]

    def assign(frame, value, track):
        bone, component, kind = track
        if kind == ROTATION:
            rot[frame][bone][component] = value
            touched[bone] = True
        elif kind == POSITION:
            pos[frame][bone][component], pos_set[frame][bone][component] = value, True
        else:
            scl[frame][bone][component], scl_set[frame][bone][component] = value, True

    for value, track in zip(values, ref_masks):
        for frame in range(count):
            assign(frame, value, track)
    offset8 = _pad(head["t16"] * 2, 16)
    for frame in range(count):
        at = head["frames_offset"] + frame * head["stride"]
        for value, track in zip(read(data, at, f"{head['t16']}h"), masks16):
            assign(frame, value, track)
        for i, (delta, track) in enumerate(zip(read(data, at + offset8, f"{head['t8']}b"), masks8)):
            assign(frame, _wrap_i16(bases8[i] if i < len(bases8) else 0, delta << 2), track)

    pscale, sscale = quantization_scale(shifts[1]), quantization_scale(shifts[0])
    delta = bool(head["flags"] & 0x200)
    blend_on = [blend[j] != 0 if j < len(blend) else True for j in range(bones)]
    frames = []
    for f in range(count):
        row = []
        for j in range(bones):
            q = [v / 32767.0 for v in rot[f][j]]
            n = math.sqrt(sum(v * v for v in q))
            q = [v / n for v in q] if n > 1e-12 else [0.0, 0.0, 0.0, 1.0]
            t, s = list(bind_t[j]), list(bind_s[j])
            for c in range(3):
                if pos_set[f][j][c]:
                    value = pos[f][j][c] * pscale
                    t[c] = bind_t[j][c] + value if (additive or delta) else value
                if scl_set[f][j][c]:
                    value = scl[f][j][c] * sscale
                    s[c] = bind_s[j][c] + value if delta else (bind_s[j][c] * value if additive else value)
            if additive:
                q = quat_multiply(bind_q[j], q)
                if not touched[j] and not blend_on[j]:
                    q = list(bind_q[j])
            elif delta and not touched[j]:
                q = list(bind_q[j])
            row.append((t, q, s))
        frames.append(row)
    animated = [touched[j] or any(pos_set[f][j][c] or scl_set[f][j][c] for f in range(count) for c in range(3))
                for j in range(bones)]
    return frames, animated, head, pairs


def trs_matrix(t, q_xyzw, s):
    x, y, z, w = q_xyzw
    r = neutral.rotation_matrix((w, x, y, z))
    return [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], t[i]] for i in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def offsets(data, model):
    """The non-zero clip pointers of a Moby record (count at +0x16, table at +0x24)."""
    (count,) = read(data, model + 0x16, "H")
    (table,) = read(data, model + 0x24)
    if count > MAX_ANIMATIONS:
        raise ValueError(f"Unreasonable animation count {count}")
    if count and not table:
        raise ValueError("Animation table is missing")
    return [p for p in read(data, table, f"{count}I") if p] if count else []


def skeleton_binds(data, sk, count):
    """(world binds, inverse binds, shifts) of a skeleton record: worlds at +8, inverses at +0xC (0: computed)."""
    world_at, inverse_at, scale_shift, translation_shift = read(data, sk + 8, "IIHH")

    def matrices(at):
        out = []
        for j in range(count):
            m = neutral.affine(neutral.rows_from_row_vector(read(data, at + 64 * j, "16f")))
            out.append([[x if math.isfinite(x) else 0.0 for x in row] for row in m])
        return out

    worlds = matrices(world_at)
    inverses = matrices(inverse_at) if inverse_at else [neutral.invert_affine(m) for m in worlds]
    return worlds, inverses, (recover_shift(scale_shift), recover_shift(translation_shift))


def actor_animations(data, model, sk, count, parents, names, rests, label):
    """Skeleton animations of one Moby for the neutral scene, plus raw values for the armature's properties.

    parents: source parent index or None per bone; names: bone names; rests: the skeleton's rest matrices (4x4, the
    same matrices the scene's bones carry), from which Blender's rest frames follow. Returns (animations, props); a
    clip that does not decode is recorded in props and skipped.
    """
    worlds, inverses, shifts = skeleton_binds(data, sk, count)
    locals_ = bind_local(worlds, inverses, parents)
    rest_local = [neutral.matmul(neutral.invert_affine(rests[p]), rests[j]) if p is not None else rests[j]
                  for j, p in enumerate(parents)]
    rest_inverse = [neutral.invert_affine(m) for m in rest_local]
    animations, props, used = [], {}, set()
    for n, at in enumerate(offsets(data, model)):
        try:
            head = header(data, at)
            frames, animated, used_head, pairs = decode_clip(data, head, locals_, shifts)
        except (ValueError, IndexError, struct.error) as error:
            props[f"animation.{n}.skipped"] = f"{type(error).__name__}: {error}"
            continue
        clip = head["name"] or f"animation_{head['index']:04d}"
        name = f"Actor_{label}_{clip}"
        while name in used:
            name += "_"
        used.add(name)
        tracks, not_trs = [], 0
        for j in range(count):
            if not animated[j]:
                continue
            track = {"bone": names[j], "frames": list(range(len(frames))), "location": [], "rotation": [],
                     "scale": []}
            previous = None
            for row in frames:
                t, q, s = row[j]
                # Pose value in the bone's rest frame: rest_local^-1 x animated local.
                loc, rotation, size, exact = neutral.decompose(neutral.matmul(rest_inverse[j], trs_matrix(t, q, s)))
                if previous is not None and sum(a * b for a, b in zip(previous, rotation)) < 0:
                    rotation = [-v for v in rotation]
                previous = rotation
                not_trs += not exact
                track["location"].append(loc)
                track["rotation"].append(rotation)
                track["scale"].append(size)
            tracks.append(track)
        key = f"animation.{n}"
        props[f"{key}.name"] = clip
        props[f"{key}.source_offset"] = at
        props[f"{key}.flags"] = head["flags"]
        props[f"{key}.stored_frames"] = head["frames"]
        props[f"{key}.stored_rate"] = head["rate"]
        props[f"{key}.pair_frames"] = pairs
        props[f"{key}.tracks"] = f"refs={head['refs']} t16={head['t16']} t8={head['t8']}"
        props[f"{key}.linear_speed"] = head["speed"]
        props[f"{key}.looping"] = bool(head["flags"] & 1)
        props[f"{key}.additive"] = bool(head["flags"] & 2)
        if not_trs:
            props[f"{key}.not_trs_keys"] = not_trs
        if not tracks:
            props[f"{key}.no_tracks"] = True
            continue
        props[f"{key}.animation"] = name
        animations.append({"name": name, "fps": max(used_head["rate"], 1.0), "tracks": tracks})
    return animations, props
