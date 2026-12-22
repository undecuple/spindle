"""Headless entry point for local builds and tests.

    blender -b --factory-startup --python-exit-code 1 -P spindle/core/cli.py -- COMMAND ...

Commands:
    readers                                       list the registered readers
    scene  SCENE.json OUT.glb [--blend OUT.blend] build a neutral scene file and export it
    read   READER_ID INPUT OUT.glb [--blend OUT.blend] [--option KEY=VALUE ...]
                                                  run a reader on the player's file, build and export
Export options for scene and read: --cameras (include cameras, for cinematic tools; ports leave them out) and
--instance-colors sidecar|inline (where per-instance vertex colours go; default sidecar). --record FILE writes a
JSON list of what the build wrote, the texture files it used and which of those the reader created, for the batch
runner's conversion cache; after a failure it lists only the files the reader created ("complete": false).

Before a read, the options are checked against what the reader declares (registry.check_options, the same check
the import dialog runs): an unknown option, a missing required one or a value outside its choices exits with 2. So
does an input the reader refuses (malformed, or an option value it cannot use). Every texture file the scene names
(from a scene file or a reader) is checked before the build (schema.check_textures): a file that is missing, a
folder, not a regular file or can't be opened for reading exits with 2, in one line naming the file and the material
slots that use it.

Exit codes: 0 done, 1 build or export failed, 2 bad arguments, options, input or scene. Only errors before the
build (arguments, options, the input, the reader, the scene's validation, its texture files) give 2. A texture file
that goes missing or unreadable after that check, while the build loads it, is a build failure: 1 in one line. An
output that can't be written (a full disk, a folder that can't be written, a path taken by a folder) is an export
failure, 1; for the colour sidecar and the --record file the message is one line (the glTF exporter and Blender's
.blend writer report their own).
Blender's own --python-exit-code 1 turns an unexpected Python error into 1 as well.
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import bpy  # noqa: E402

from spindle.core import build, export, files, registry, schema  # noqa: E402


def empty_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def write_record(path, scene, folder, out, blend):
    """List the files this build wrote, the texture files it used and, of those, the ones the reader created rather
    than found already in place (absolute paths), as JSON."""
    outputs = [os.path.abspath(out)] + [p for p in (export.sidecar_path(os.path.abspath(out)),) if os.path.isfile(p)]
    if blend:
        outputs.append(os.path.abspath(blend))
    textures = [t["path"] if os.path.isabs(t["path"]) else os.path.join(folder, t["path"])
                for t in scene.get("textures") or []]
    with open(path, "w", encoding="utf-8") as stream:
        json.dump({"complete": True, "outputs": outputs, "textures": [os.path.abspath(t) for t in textures],
                   "created": list(files.created)}, stream, indent=1)


def write_partial_record(path):
    """After a failed read or build: list only the files the reader created, so the batch runner can remove them.
    A record that can't be written is reported in one line; the exit code stays the failure's own."""
    try:
        with open(path, "w", encoding="utf-8") as stream:
            json.dump({"complete": False, "created": list(files.created)}, stream, indent=1)
    except OSError as error:
        print(f"spindle: could not write the record: {error}", file=sys.stderr)


def finish(scene, folder, out, blend, cameras=False, instance_colors="sidecar", record=None):
    empty_scene()
    collection = build.build(scene, folder)
    passed = export.export_gltf(os.path.abspath(out), collection, instance_colors=instance_colors,
                                export_cameras=cameras)
    if blend:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(blend))
    if record:
        write_record(record, scene, folder, out, blend)
    print(f"spindle: wrote {out} ({len(collection.all_objects)} objects; exporter options {len(passed)})")


def finish_or_fail(*args):
    """finish(), with an output that can't be written, or a texture file that can't be loaded during the build,
    reported in one line as an export failure: 1, not the 2 of bad arguments or input. Returns the exit code."""
    try:
        finish(*args)
    except OSError as error:
        print(f"spindle: export failed: {error}", file=sys.stderr)
        return 1
    return 0


def main(argv):
    parser = argparse.ArgumentParser(prog="spindle", description="Spindle headless commands")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("readers")
    s = sub.add_parser("scene")
    s.add_argument("scene")
    s.add_argument("out")
    s.add_argument("--blend")
    r = sub.add_parser("read")
    for p in (s, r):
        p.add_argument("--cameras", action="store_true")
        p.add_argument("--instance-colors", choices=("sidecar", "inline"), default="sidecar")
        p.add_argument("--record")
    r.add_argument("reader")
    r.add_argument("input")
    r.add_argument("out")
    r.add_argument("--blend")
    r.add_argument("--option", action="append", default=[])
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return 2 if stop.code else 0
    registry.load_formats()
    finished = False
    try:
        if args.command == "readers":
            for reader in registry.registry.all():
                print(f"{reader.id}\t{reader.label}\t{' '.join(reader.extensions)}")
            return 0
        if args.command == "scene":
            with open(args.scene, encoding="utf-8") as stream:
                scene = json.load(stream)
            schema.check_textures(schema.validate(scene), os.path.dirname(os.path.abspath(args.scene)))
            code = finish_or_fail(scene, os.path.dirname(os.path.abspath(args.scene)), args.out, args.blend,
                                  args.cameras, args.instance_colors, args.record)
            finished = code == 0
            return code
        reader = registry.registry.get(args.reader)
        options = {}
        for item in args.option:
            key, sep, value = item.partition("=")
            if not sep:
                raise registry.RegistryError(f"--option {item!r}: use KEY=VALUE")
            options[key] = value
        if not os.path.exists(args.input):
            raise FileNotFoundError(args.input)
        scene = schema.validate(registry.run_reader(reader, args.input, options))
        schema.check_textures(scene, os.path.dirname(os.path.abspath(args.input)))
        code = finish_or_fail(scene, os.path.dirname(os.path.abspath(args.input)), args.out, args.blend,
                              args.cameras, args.instance_colors, args.record)
        finished = code == 0
        return code
    except (OSError, json.JSONDecodeError, schema.SchemaError, registry.RegistryError) as error:
        print(f"spindle: {error}", file=sys.stderr)
        return 2
    finally:
        if getattr(args, "record", None) and not finished:
            write_partial_record(args.record)


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    code = main(argv)
    if code:
        sys.exit(code)
