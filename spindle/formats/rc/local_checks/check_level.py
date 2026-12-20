"""Local opt-in check of rc.level against the player's own copy. Never run by tests/run.sh or CI.

    python3 -m spindle.formats.rc.local_checks.check_level --game rc1 [--level N] PATH OUT_DIR

PATH is the player's own PS3arc.psarc / levelN folder (HD) or level_cached.psarc (later profiles); it is required
and never searched for. OUT_DIR receives the decoded textures and must be outside PATH's folder (and not above it).
The check reads the source a second time, independently of the scene, and compares: every placement's matrix and
model id with the source bytes, the object translation with the matrix, mesh face and material indices, texture
files and their sizes. It prints counts only (no names, paths or bytes from the game). Exit code 0 when every
comparison holds.

Ported in spirit from rc-blender's verify.py, verify_placements.py and verify_materials.py, which checked .blend files;
this one checks the neutral scene, before Blender.
"""
import argparse
import os
import struct
import sys
from collections import Counter

from ....core import schema
from .. import HD, PROFILES, read_level
from ..binary import read, source


def close(a, b, tol=1e-4):
    return all(abs(x - y) <= tol * max(1.0, abs(y)) for x, y in zip(a, b))


def check(scene, path, game, level):
    failures = Counter()
    counts = Counter()
    root = scene["objects"][0]["properties"]
    if game in HD:
        index, get = source(path)
        blobs = {"engine": bytes(get(index[level, "engine"]))}
    else:
        from ..ighw import Level
        source_level = Level(path, game)
        if source_level.digest != root["placement_sha256"]:
            failures["placement digest"] += 1
        zones = source_level.zones
    for obj in scene["objects"][1:]:
        props = obj.get("properties", {})
        counts[props.get("rc_group", "?")] += 1
        if "source_matrix" not in props:
            continue
        raw = [float(x) for x in props["source_matrix"].split()]
        row = props["source_offset"]
        if game in HD:
            data = blobs["engine"]
            if read(data, row + 80)[0] != props["model_id"]:
                failures["model id"] += 1
        else:
            data = zones[int(props["zone_id"], 16)].data
        # Compare bytes, not floats: a Shrub's +0x3C is a u32 and may be a NaN bit pattern.
        if read(data, row, "64s")[0].hex() != props["source_matrix_hex"]:
            failures["matrix bytes"] += 1
        stored = read(data, row, "16f")
        if any(a == a and struct.pack(">f", a) != struct.pack(">f", b) for a, b in zip(stored, raw)):
            failures["matrix floats"] += 1
        if not close(obj["translation"], raw[12:15]):
            failures["translation"] += 1
        if props.get("rc_matrix_not_trs"):
            counts["matrices with shear"] += 1
    for mesh in scene["meshes"]:
        n = len(mesh["positions"])
        if any(max(f) >= n for f in mesh["faces"]):
            failures["face index"] += 1
        if any(m >= len(scene["materials"]) for m in mesh["face_materials"]):
            failures["material index"] += 1
        counts["faces"] += len(mesh["faces"])
    # Degenerate triangles are in each mesh's properties, or on the root for a mesh with no schema faces.
    texts = [v for k, v in root.items() if k.endswith(".degenerate")]
    texts += [m["properties"]["degenerate"] for m in scene["meshes"] if "degenerate" in m.get("properties", {})]
    counts["degenerate triangles"] = sum(len(v.split(";")) for v in texts)
    for tex in scene["textures"]:
        if not os.path.isfile(tex["path"]) or os.path.getsize(tex["path"]) < 16:
            failures["texture file"] += 1
        counts["textures"] += 1
    counts["materials"] = len(scene["materials"])
    return counts, failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--game", required=True, choices=PROFILES)
    parser.add_argument("--level", type=int, help="HD level number")
    parser.add_argument("path", help="the player's own source file or folder")
    parser.add_argument("out", help="texture folder, not in, inside or above the source's folder")
    args = parser.parse_args(argv)
    options = {"game": args.game, "texture_dir": args.out}
    if args.level is not None:
        options["level"] = str(args.level)
    scene = schema.validate(read_level(args.path, options))
    level = scene["objects"][0]["properties"].get("rc_level")
    counts, failures = check(scene, args.path, args.game, level)
    for key, value in sorted(counts.items()):
        print(f"{key}: {value}")
    for key, value in sorted(failures.items()):
        print(f"FAIL {key}: {value}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
