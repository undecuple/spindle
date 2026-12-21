"""Godot import test: what Godot 4.7 makes of Spindle's glTF, beyond what the glTF validator can see.

    python3 tests/godot_import.py OUT_FOLDER     # Blender on PATH; Godot from $SPINDLE_GODOT or godot on PATH

Exports synthetic scenes through the headless CLI (the core fixture, clips at 15, 30 and 60 fps, a Killzone 3 level
and an R&C HD level), imports them into a throwaway Godot project with `godot --headless --import`, then loads and
instantiates each one in Godot (tests/godot_check.gd) and checks:
- resource sharing: objects that share a mesh in the scene share one Mesh resource in Godot;
- metadata: each object's custom properties arrive as the node's glTF extras;
- skin bindings: the skinned mesh has a Skin with a bind per bone and a Skeleton3D holding the rig's bones;
- animation times: every clip's length is its last source key in seconds, whatever its frame rate;
- the per-instance colour sidecar a node's extras name sits beside the GLB.
A structurally valid GLB can still carry a wrong duration or a dangling sidecar; this is where they show. Clip
lengths only: whether Godot's import keeps every intermediate key of a fast clip is a check of the port's import
settings, not of Spindle's export.

Prints every failed check and exits 1 if there was one. Uses only synthetic files the test writes.
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]

import fixture  # noqa: E402
import kz3_fixture  # noqa: E402
import test_rc_hd_level  # noqa: E402

out = os.path.abspath(sys.argv[1])
project = os.path.join(out, "project")
os.makedirs(project, exist_ok=True)
blender = shutil.which("blender")
godot = os.environ.get("SPINDLE_GODOT") or shutil.which("godot")
if not blender or not godot:
    sys.exit(f"godot import: needs blender and godot (found {blender}, {godot})")

checks = 0
failures = []


def check(condition, text):
    global checks
    checks += 1
    if not condition:
        failures.append(text)
        print("FAIL:", text)


def run(cmd, log, env=None):
    with open(log, "w", encoding="utf-8") as stream:
        res = subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT, text=True, env=env, timeout=600)
    if res.returncode:
        with open(log, encoding="utf-8") as stream:
            print(stream.read()[-2000:])
        sys.exit(f"godot import: {' '.join(cmd[:4])} ... exited {res.returncode} (log: {log})")


def cli(name, *args):
    run([blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P",
         os.path.join(ROOT, "spindle", "core", "cli.py"), "--"] + list(args), os.path.join(out, f"{name}.log"))


# Clips at three rates, each one second long, on a rig and on a camera (the last key is at 1 s).
RATES = {"walk15": 15, "sway30": 30, "jitter60": 60}


def timing_scene():
    anims = [{"name": name, "skeleton": 0, "fps": fps, "tracks": [
        {"bone": "root", "frames": list(range(fps + 1)), "location": [[f % 2, 0, 0] for f in range(fps + 1)]}]}
        for name, fps in RATES.items()]
    anims.append({"name": "dolly30", "object": 1, "fps": 30,
                  "tracks": [{"frames": [0, 9, 30], "location": [[0, 1, 5], [1, 1, 5], [3, 1, 5]]}]})
    return {"schema": "spindle/scene", "version": 1, "name": "timing", "units": {"up": "Y", "scale": 1.0},
            "skeletons": [{"name": "chain", "bones": [
                {"name": "root", "parent": None, "matrix": fixture.translation(0, 0, 0), "length": 1.0}]}],
            "animations": anims,
            "objects": [{"name": "rig", "skeleton": 0}, {"name": "cam", "camera": {"yfov": 0.8}}]}


src = os.path.join(out, "src")
core_scene = fixture.write(os.path.join(src, "core"))
timing = os.path.join(src, "timing")
os.makedirs(timing, exist_ok=True)
with open(os.path.join(timing, "scene.json"), "w", encoding="utf-8") as stream:
    json.dump(timing_scene(), stream)
game = kz3_fixture.write(os.path.join(src, "kz3"))
level = os.path.join(src, "rc", "level0")
if not os.path.isdir(level):
    level = test_rc_hd_level.write_level(os.path.join(src, "rc"), test_rc_hd_level.engine_blob(),
                                         test_rc_hd_level.vram_blob())

cli("core", "scene", core_scene, os.path.join(project, "core.glb"), "--cameras")
cli("timing", "scene", os.path.join(timing, "scene.json"), os.path.join(project, "timing.glb"), "--cameras")
cli("kz3", "read", "kz3.level", os.path.join(game, "level.core"), os.path.join(project, "kz3.glb"),
    "--option", f"rtti={os.path.join(game, 'rtti.json')}", "--option", f"shared={os.path.join(game, 'shared.core')}",
    "--option", f"textures={os.path.join(out, 'tex-kz3')}")
cli("rc1", "read", "rc.level", level, os.path.join(project, "rc1.glb"), "--option", "game=rc1",
    "--option", f"texture_dir={os.path.join(out, 'tex-rc1')}")

with open(os.path.join(project, "project.godot"), "w", encoding="utf-8") as stream:
    stream.write('config_version=5\n\n[application]\n\nconfig/name="spindle-import-check"\n')
shutil.copy(os.path.join(HERE, "godot_check.gd"), os.path.join(project, "godot_check.gd"))
env = dict(os.environ, HOME=os.path.join(out, "godot-home"))
os.makedirs(env["HOME"], exist_ok=True)
scenes = ["core.glb", "timing.glb", "kz3.glb", "rc1.glb"]
run([godot, "--headless", "--path", project, "--import"], os.path.join(out, "godot-import.log"), env)
for name in scenes:
    check(os.path.isfile(os.path.join(project, name + ".import")), f"Godot imported {name}")
log = os.path.join(out, "godot-check.log")
run([godot, "--headless", "--path", project, "--script", "res://godot_check.gd", "--"] + scenes, log, env)
with open(log, encoding="utf-8") as stream:
    line = next((x for x in stream if x.startswith("SPINDLE_GODOT ")), None)
check(line is not None, f"godot_check.gd printed its result (log: {log})")
if line is None:
    sys.exit(1)
result = json.loads(line[len("SPINDLE_GODOT "):])


def nodes(scene):
    """name -> facts. glTF node names arrive as Godot node names (Godot may suffix duplicates)."""
    return {n["name"]: n for n in result[scene]["nodes"]}


def extras(node):
    return node["meta"].get("extras", {})


def close(a, b, tol=1e-3):
    return abs(a - b) <= tol


# The core fixture: crate.0 and crate.1 share one mesh (crate.2 has its own colour copy), extras arrive, the column is bound to the rig, clips keep their
# lengths, and crate.1's colours point at the sidecar beside the GLB.
core = nodes("core.glb")
crates = [core.get(f"crate.{i}") or core.get(f"crate_{i}") for i in range(3)]
check(all(crates), f"core.glb: crates {sorted(core)}")
if all(crates):
    check(crates[0]["mesh"] and crates[0]["mesh"] == crates[1]["mesh"],
          f"core.glb: crate.0 and crate.1 share one Mesh: {[c['mesh'] for c in crates]}")
    check(crates[2]["mesh"] and crates[2]["mesh"] != crates[0]["mesh"],
          f"core.glb: crate.2's colour copy is its own Mesh: {[c['mesh'] for c in crates]}")
    check(extras(crates[0]).get("kind") == "crate" and extras(crates[0]).get("id") == 0,
          f"core.glb: crate.0 metadata {crates[0]['meta']}")
    colours = extras(crates[1]).get("spindle_instance_colors", {})
    check(isinstance(colours, dict) and colours.get("file") and
          os.path.isfile(os.path.join(project, colours.get("file", ""))),
          f"core.glb: crate.1's colour sidecar {colours} sits beside the GLB")
column = next((n for n in result["core.glb"]["nodes"] if n["class"] == "MeshInstance3D" and n["skin"]), None)
check(column is not None, "core.glb: a skinned MeshInstance3D")
if column:
    skeleton = next((n for n in result["core.glb"]["nodes"] if n["path"] == column["skeleton"]), None)
    check(skeleton is not None and skeleton.get("bones") == ["root", "mid", "tip"],
          f"core.glb: the column's skeleton {column['skeleton']} has root, mid, tip: {skeleton}")
    check(column["skin_binds"] == 3, f"core.glb: the column's skin binds 3 bones, got {column['skin_binds']}")
want = {a["name"]: max(f for t in a["tracks"] for f in t["frames"]) / a["fps"] for a in fixture.scene()["animations"]}
got = result["core.glb"]["animations"]
for name, length in want.items():
    check(name in got and close(got[name], length), f"core.glb: {name} lasts {got.get(name)} s, expected {length:.4f}")

# Clips at 15, 30 and 60 fps all last one second.
got = result["timing.glb"]["animations"]
for name in list(RATES) + ["dolly30"]:
    check(name in got and close(got[name], 1.0), f"timing.glb: {name} lasts {got.get(name)} s, expected 1.0")

# Killzone 3: the quad is one Mesh for both crates and the multi-part object's first part, the LOD sheet another for
# the LOD object and the second part; the root's extras arrive.
kz3 = nodes("kz3.glb")
quad = [kz3.get(n) or kz3.get(n.replace("_", ".")) for n in ("crate_1", "crate_2", "multi_0")]
sheet = [kz3.get(n) or kz3.get(n.replace("_", ".")) for n in ("lod", "multi_1")]
check(all(quad) and quad[0]["mesh"] and len({q["mesh"] for q in quad}) == 1,
      f"kz3.glb: crate_1, crate_2 and multi.0 share one Mesh: {[q and q.get('mesh') for q in quad]}")
check(all(sheet) and sheet[0]["mesh"] and sheet[0]["mesh"] == sheet[1]["mesh"] != (quad[0] or {}).get("mesh"),
      f"kz3.glb: lod and multi.1 share another Mesh: {[s and s.get('mesh') for s in sheet]}")
root = kz3.get("level")
check(root is not None and extras(root).get("kz3_instances_placed") == 4, f"kz3.glb: root metadata {root}")

# R&C: the two instances of the placed Tie share one Mesh and keep their source matrix in their extras.
rc1 = result["rc1.glb"]["nodes"]
ties = [n for n in rc1 if n["class"] == "MeshInstance3D" and n["name"].startswith("Tie_")]
check(len(ties) == 2 and ties[0]["mesh"] and ties[0]["mesh"] == ties[1]["mesh"],
      f"rc1.glb: two Tie instances share one mesh: {[(t['name'], t['mesh']) for t in ties]}")
check(all(isinstance(extras(t).get("source_matrix"), str) for t in ties), f"rc1.glb: Tie metadata {ties[:1]}")

print(f"godot import: {'FAIL' if failures else 'PASS'} ({checks} checks, {len(failures)} failed)")
sys.exit(1 if failures else 0)
