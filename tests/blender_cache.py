"""Headless Blender test of the conversion cache with real builds: the batch runner, cli.py's --record and the
cache, on the synthetic scene from tests/fixture.py.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_cache.py -- OUT_FOLDER

Fails (exit 1) on the first wrong result.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bpy  # noqa: E402

import fixture  # noqa: E402
from spindle.core import batch, cache  # noqa: E402

checks = 0


def check(condition, text):
    global checks
    if not condition:
        raise AssertionError(text)
    checks += 1


out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else os.path.join(HERE, "..", "local", "cache")
scene = fixture.write(os.path.join(out, "source"))
built = os.path.join(out, "built")
os.makedirs(built, exist_ok=True)
jobs = [{"reader": None, "input": scene, "output": os.path.join(built, "synthetic.glb"),
         "blend": os.path.join(built, "synthetic.blend")}]
# The blender on PATH first: on Nix it is a wrapper that sets up Blender's Python packages, which the bare binary
# (bpy.app.binary_path) lacks.
blender = shutil.which("blender") or bpy.app.binary_path


def run():
    store = cache.Cache(os.path.join(out, "cache"), blender=blender, runner=subprocess.run)
    with contextlib.redirect_stdout(io.StringIO()) as printed:
        done = batch.run(jobs, blender=blender, cache=store)
    print(printed.getvalue().strip().splitlines()[-1])
    return done, store


done, store = run()
check((done, store.stats.misses, store.stats.stored) == (1, 1, 1), f"first run: {store.stats.line()}")
check("Blender " in store.tool(None), "the tool version names Blender's version")
entry_files = [p for p in os.listdir(os.path.join(out, "cache", "entries")) if not p.startswith(".")]
entry = os.path.join(out, "cache", "entries", entry_files[0])
entry = os.path.join(entry, os.listdir(entry)[0], "entry.json")
with open(entry) as stream:
    roles = sorted(f["role"] for f in json.load(stream)["files"])
check(roles == ["blend", "output", "sidecar"], f"stored roles {roles}: the .glb, its sidecar and the .blend")
with open(jobs[0]["output"], "rb") as stream:
    first = stream.read()

done, store = run()
check((done, store.stats.up_to_date) == (0, 1), f"second run converts nothing: {store.stats.line()}")

os.remove(jobs[0]["output"])
done, store = run()
check((done, store.stats.restored) == (0, 1), f"a deleted output is restored: {store.stats.line()}")
with open(jobs[0]["output"], "rb") as stream:
    check(stream.read() == first, "the restored .glb is the first build's")

fixture.png(os.path.join(out, "source", "checker.png"), 16, 16)
done, store = run()
check((done, store.stats.misses) == (1, 1), f"a changed texture converts again: {store.stats.line()}")

print(f"blender cache: PASS ({checks} checks)")
