"""Local opt-in check of rc.actor / rc.hd_actor against the player's own copy. Never run by tests/run.sh or CI.

    python3 -m spindle.formats.rc.local_checks.check_actors --game a4o PATH OUT_DIR [--option KEY=VALUE]
    python3 -m spindle.formats.rc.local_checks.check_actors --game rc1 PATH OUT_DIR --option pack=mobyload3

PATH (required, never searched for) is the player's own level_cached.psarc (later profiles) or PS3arc.psarc / levelN
folder (HD). OUT_DIR receives decoded textures and must be outside PATH's folder (and not above it). Prints counts
only: models read and skipped (with reasons), bones, and the raw skin-weight sums (skin normalize false keeps them raw
in Blender; glTF export normalises them). rc-blender's verify.py checked normalised weights in Blender. Exit code 0 when the scene validates
and at least one model was read.
"""
import argparse
import sys
from collections import Counter

from ....core import schema
from .. import HD, PROFILES, read_actor, read_hd_actor


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--game", required=True, choices=PROFILES)
    parser.add_argument("path", help="the player's own source file or folder")
    parser.add_argument("out", help="texture folder, not in, inside or above the source's folder")
    parser.add_argument("--option", action="append", default=[], help="KEY=VALUE reader option (level, pack, id, actors)")
    args = parser.parse_args(argv)
    options = {"game": args.game, "texture_dir": args.out}
    for item in args.option:
        key, sep, value = item.partition("=")
        if not sep:
            parser.error(f"--option {item!r}: use KEY=VALUE")
        options[key] = value
    reader = read_hd_actor if args.game in HD else read_actor
    scene = schema.validate(reader(args.path, options))
    root = scene["objects"][0]["properties"]
    counts = Counter()
    reasons = Counter(v for k, v in root.items() if k.endswith(".skipped"))
    counts["models"] = root.get("rc_count_actor", 0)
    counts["skeletons"] = len(scene["skeletons"])
    counts["bones"] = sum(len(s["bones"]) for s in scene["skeletons"])
    for mesh in scene["meshes"]:
        counts["vertices"] += len(mesh["positions"])
        for weights in mesh.get("skin", {}).get("weights", []):
            total = sum(weights)
            if not weights:
                counts["vertices without weights"] += 1
            elif abs(total - 1) > 1e-3:
                counts["vertices with weight sum not 1"] += 1
    for key, value in sorted(counts.items()):
        print(f"{key}: {value}")
    for reason, value in sorted(reasons.items()):
        print(f"skipped ({reason}): {value}")
    return 0 if counts["models"] else 1


if __name__ == "__main__":
    sys.exit(main())
