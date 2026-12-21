#!/usr/bin/env python3
"""Build Spindle's add-on zip with Blender's own extension builder, and optionally prove it installs
(standard library only).

    python3 tools/build_extension.py [--blender PATH] [--out DIR] [--check]

Runs `blender --command extension validate spindle`, then
`blender --command extension build --source-dir spindle --output-dir DIR` (default: dist/), and prints the zip's
path. The zip installs on Windows, macOS and Linux through Edit > Preferences > Get Extensions > Install from Disk,
or `blender --command extension install-file -r user_default -e ZIP`.

--check installs the zip into a temporary Blender user folder (BLENDER_USER_RESOURCES), enables it, and checks
that Spindle's import and export operators are registered, without touching your own Blender settings.

Blender comes from --blender, then $SPINDLE_BLENDER, then PATH. Exit codes: 0 done, 1 a step failed, 2 bad usage
or Blender not found.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = r"""
import addon_utils, bpy, sys
mod = "bl_ext.user_default.spindle"
addon_utils.enable(mod, default_set=True)
# bpy.ops answers any name, so look the operator classes up in bpy.types, where only registered ones exist.
ok = mod in bpy.context.preferences.addons and all(
    hasattr(bpy.types, "SPINDLE_OT_" + op) for op in ("import_scene", "import_game", "export_godot"))
print("SPINDLE_INSTALL_CHECK", "ok" if ok else "missing")
sys.exit(0 if ok else 1)
"""


def find_blender(given=None):
    for cand in (given, os.environ.get("SPINDLE_BLENDER"), shutil.which("blender")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return os.path.abspath(cand)
        if cand and given and cand == given:
            return None
    return None


def step(label, cmd, env=None):
    res = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    if res.returncode != 0:
        tail = "\n".join((res.stdout + res.stderr).strip().splitlines()[-15:])
        print(f"build_extension: {label} failed (exit {res.returncode}):\n{tail}", file=sys.stderr)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--blender")
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--check", action="store_true", help="install the zip into a temporary Blender user folder")
    args = ap.parse_args(argv)
    blender = find_blender(args.blender)
    if not blender:
        print("build_extension: Blender not found: pass --blender PATH or set SPINDLE_BLENDER", file=sys.stderr)
        return 2
    if step("validate", [blender, "--command", "extension", "validate", "spindle"]).returncode:
        return 1
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    before = set(os.listdir(out))
    res = step("build", [blender, "--command", "extension", "build", "--source-dir", "spindle", "--output-dir", out])
    if res.returncode:
        return 1
    made = sorted(n for n in set(os.listdir(out)) - before if n.endswith(".zip")) or \
        sorted(n for n in os.listdir(out) if n.startswith("spindle-") and n.endswith(".zip"))
    if not made:
        print("build_extension: the build printed no zip", file=sys.stderr)
        return 1
    zip_path = os.path.join(out, made[-1])
    print(f"build_extension: {zip_path}")
    if args.check:
        with tempfile.TemporaryDirectory(prefix="spindle-install-") as tmp:
            env = dict(os.environ, BLENDER_USER_RESOURCES=tmp, HOME=tmp)
            if step("install", [blender, "--command", "extension", "install-file", "-r", "user_default", "-e",
                                zip_path], env).returncode:
                return 1
            res = step("enable", [blender, "-b", "--python-exit-code", "1", "--python-expr", CHECK], env)
            if res.returncode or "SPINDLE_INSTALL_CHECK ok" not in res.stdout:
                return 1
        print("build_extension: the zip installs, enables and registers its operators")
    return 0


if __name__ == "__main__":
    sys.exit(main())
