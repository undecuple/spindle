"""Headless Blender test of the installed add-on and of the CLI's answers to bad reader options.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_addon.py -- OUT_FOLDER

Builds the extension zip with Blender's own builder, installs it into a throwaway Blender profile under OUT_FOLDER,
and, in a second Blender running from that profile, imports synthetic R&C and Killzone 3 files through the installed
File > Import > Game file operator (spindle.import_game): every R&C reader with its game profile, and both Killzone 3
input forms (loose core with the RTTI schema, archive with its entry). Without a required option, or with a bad one,
the operator must refuse with a message naming the option, and build nothing. Then the headless CLI must answer the
same mistakes, and a malformed input, with exit code 2 and no traceback.

Registration alone does not prove the importer works: these imports go through the operator the user clicks.
Fails (exit 1) on the first wrong result. Uses only synthetic files the tests write.
"""
import json
import os
import shutil
import subprocess
import sys

CHILD = "--spindle-addon-child"
MODULE = "bl_ext.user_default.spindle"


def child(plan_path):
    """Runs in the second Blender: enable the installed zip, run every planned import, write the results."""
    import addon_utils
    import bpy

    with open(plan_path, encoding="utf-8") as stream:
        plan = json.load(stream)
    addon_utils.enable(MODULE, default_set=True)
    ui = sys.modules.get(MODULE + ".core.ui")
    results = {"installed": bool(ui) and os.path.realpath(ui.__file__).startswith(os.path.realpath(plan["profile"])),
               "cases": []}
    for case in plan["cases"]:
        before = set(bpy.data.collections)
        result = {}
        try:
            done = bpy.ops.spindle.import_game(
                filepath=case["input"], reader=case["reader"],
                options=[{"name": k, "value": v} for k, v in case["options"].items()])
            result["status"] = sorted(done)
        except (RuntimeError, TypeError) as error:
            result["error"] = f"{type(error).__name__}: {error}"
        result["objects"] = sum(len(c.all_objects) for c in bpy.data.collections if c not in before)
        results["cases"].append(result)
    # The dialog's own state: one row per reader option, choice and path fields that write the plain value, and the
    # problems the dialog shows before the user presses Import.
    dialog = {}
    try:
        props = bpy.context.window_manager.operator_properties_last("spindle.import_game")
        ui.sync_options(props)
        rows = {(i.reader, i.name): i for i in props.rows}
        dialog["rows"] = sorted(f"{r}:{n}" for r, n in rows)
        props.options.clear()
        props.from_dialog = True
        game = rows["rc.level", "game"]
        game.value = ""
        rows["rc.collision", "game"].value = "tods"
        props.reader = "rc.level"
        props.filepath = plan["cases"][0]["input"]
        dialog["problems_unset"] = ui.dialog_problems(props)
        game.choice = "rc3"
        dialog["choice_writes_value"] = game.value
        game.value = "RC2"
        dialog["choice_reads_value"] = game.choice
        dialog["problems_set"] = ui.dialog_problems(props)
        rtti = rows["kz3.level", "rtti"]
        rtti.file = "/somewhere/rtti.json"
        dialog["file_writes_value"] = rtti.value
        textures = rows["kz3.level", "textures"]
        textures.folder = "/somewhere/textures"
        dialog["folder_writes_value"] = textures.value
        # The panel itself: draw() into a layout that records what it shows (there is no window in the background).
        game.value = ""
        dialog["panel_rc"] = draw(ui, props, "rc.level", plan["cases"][0]["input"])
        dialog["panel_kz3"] = draw(ui, props, "kz3.level", plan["kz3_archive"])
    except Exception as error:  # noqa: BLE001 - reported to the parent as a failed check
        dialog["error"] = f"{type(error).__name__}: {error}"
    results["dialog"] = dialog
    with open(plan["results"], "w", encoding="utf-8") as stream:
        json.dump(results, stream, indent=1)


class Recorder:
    """A stand-in for a Blender UILayout that records the fields and labels draw() puts in it."""
    def __init__(self, shown):
        self.shown, self.alert = shown, False

    def prop(self, data, name, text=None):
        self.shown.append(["prop", getattr(data, "name", ""), name, text])

    def label(self, text="", icon="NONE"):
        self.shown.append(["label", text, icon])

    def column(self, align=False):
        return self

    def box(self):
        return self


def draw(ui, props, reader, filepath):
    import types
    shown = []
    panel = types.SimpleNamespace(layout=Recorder(shown), reader=reader, filepath=filepath, rows=props.rows,
                                  options=props.options, from_dialog=True, show_help=True)
    ui.SPINDLE_OT_import_game.draw(panel, None)
    return shown


if CHILD in sys.argv:
    child(sys.argv[sys.argv.index(CHILD) + 1])
    sys.exit(0)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import bpy  # noqa: E402

checks = 0


def check(condition, text):
    global checks
    if not condition:
        raise AssertionError(text)
    checks += 1


def run(cmd, env=None, log=None):
    res = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    if log:
        with open(log, "w", encoding="utf-8") as stream:
            stream.write(res.stdout + res.stderr)
    return res


out = os.path.abspath(sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv
                      else os.path.join(ROOT, "local", "blender_addon"))
os.makedirs(out, exist_ok=True)
# The blender on PATH, as tests/kz3_cli.sh uses (tests/run.py puts the chosen one first): a packaged Blender's
# launcher may add flags the bare binary (bpy.app.binary_path) lacks, such as Nix's --python-use-system-env.
blender = shutil.which("blender") or bpy.app.binary_path

# Build the zip from this checkout, before anything here imports (and caches) the package.
dist = os.path.join(out, "dist")
os.makedirs(dist, exist_ok=True)
res = run([blender, "--command", "extension", "build", "--source-dir", os.path.join(ROOT, "spindle"),
           "--output-dir", dist], log=os.path.join(out, "build.log"))
zips = sorted(n for n in os.listdir(dist) if n.startswith("spindle-") and n.endswith(".zip"))
check(res.returncode == 0 and zips, f"extension build (exit {res.returncode}): {res.stdout[-400:]}{res.stderr[-400:]}")
profile = os.path.join(out, "profile")
os.makedirs(profile, exist_ok=True)
env = {k: v for k, v in os.environ.items() if k != "SPINDLE_KZ3_RTTI"}
env.update(BLENDER_USER_RESOURCES=profile, HOME=profile)
res = run([blender, "--command", "extension", "install-file", "-r", "user_default", "-e",
           os.path.join(dist, zips[-1])], env, os.path.join(out, "install.log"))
check(res.returncode == 0, f"extension install (exit {res.returncode}): {res.stdout[-400:]}{res.stderr[-400:]}")

# Synthetic inputs, the same fixtures the reader tests use.
import kz3_fixture  # noqa: E402
import rc_fixtures as fx  # noqa: E402
import test_rc_actors  # noqa: E402
import test_rc_hd_actors  # noqa: E402
import test_rc_hd_level  # noqa: E402
import test_rc_tods  # noqa: E402


def source(name):
    folder = os.path.join(out, "src", name)
    os.makedirs(folder, exist_ok=True)
    return folder


def fresh(folder):
    """A level folder the HD writer can create (it refuses one that exists)."""
    level = os.path.join(folder, "level0")
    return test_rc_hd_level.write_level(folder, test_rc_hd_level.engine_blob(), test_rc_hd_level.vram_blob()) \
        if not os.path.isdir(level) else level


hd_level = fresh(source("hd"))
hd_actor = os.path.join(source("hd-actor"), "level0")
if not os.path.isdir(hd_actor):
    engine = test_rc_hd_actors.with_resident(test_rc_hd_level.engine_blob(),
                                             [(5, test_rc_hd_actors.skinned()), (6, test_rc_hd_actors.rigid())])
    hd_actor = test_rc_hd_level.write_level(source("hd-actor"), engine, test_rc_hd_level.vram_blob())
later_actor = test_rc_actors.cache(os.path.join(source("a4o"), "level_cached.psarc"))
collision = os.path.join(source("tods"), "collision.dat")
with open(collision, "wb") as stream:
    stream.write(test_rc_tods.collision_dat())
game = kz3_fixture.write(source("kz3"))
core, archive, rtti = (os.path.join(game, n) for n in ("level.core", "level.psarc", "rtti.json"))
broken = os.path.join(source("broken"), "level_cached.psarc")
with open(broken, "wb") as stream:
    stream.write(b"PSAR" + bytes(12))


def tex(name):
    return os.path.join(out, "tex", name)


# (label, reader, input, options, expected: "ok" or the words the refusal must contain)
CASES = [
    ("rc.level rc1", "rc.level", hd_level, {"game": "rc1", "texture_dir": tex("hd")}, "ok"),
    ("rc.hd_actor rc1", "rc.hd_actor", hd_actor, {"game": "rc1", "texture_dir": tex("hda")}, "ok"),
    ("rc.actor a4o", "rc.actor", later_actor, {"game": "a4o", "texture_dir": tex("a4o")}, "ok"),
    ("rc.collision tods", "rc.collision", collision, {"game": "tods"}, "ok"),
    ("kz3 loose core", "kz3.level", core, {"rtti": rtti, "shared": os.path.join(game, "shared.core"),
                                           "textures": tex("kz3-files")}, "ok"),
    ("kz3 archive", "kz3.level", archive, {"rtti": rtti, "entry": "LocalCachePS3/lumps/level.core",
                                           "shared": "LocalCachePS3/lumps/shared.core",
                                           "textures": tex("kz3-archive")}, "ok"),
    ("rc.level without game", "rc.level", hd_level, {}, ["game", "rc1", "nexus"]),
    ("rc.hd_actor without game", "rc.hd_actor", hd_actor, {}, ["game", "dlhd"]),
    ("rc.actor without game", "rc.actor", later_actor, {}, ["game", "tods"]),
    ("rc.collision without game", "rc.collision", collision, {}, ["game", "tods"]),
    ("rc.level unknown profile", "rc.level", hd_level, {"game": "rc9"}, ["game", "rc9"]),
    ("rc.hd_actor later profile", "rc.hd_actor", hd_actor, {"game": "tods"}, ["game", "tods"]),
    ("rc.level misspelt option", "rc.level", hd_level, {"game": "rc1", "texture_folder": tex("x")},
     ["texture_folder"]),
    ("kz3 core without rtti", "kz3.level", core, {}, ["rtti"]),
    ("kz3 archive without entry", "kz3.level", archive, {"rtti": rtti}, ["entry"]),
    ("kz3 bad occluders", "kz3.level", core, {"rtti": rtti, "occluders": "yes"}, ["occluders", "yes"]),
]

plan = {"profile": profile, "results": os.path.join(out, "addon-results.json"), "kz3_archive": archive,
        "cases": [{"reader": r, "input": i, "options": o} for _, r, i, o, _ in CASES]}
with open(os.path.join(out, "addon-plan.json"), "w", encoding="utf-8") as stream:
    json.dump(plan, stream, indent=1)
res = run([blender, "-b", "--python-exit-code", "1", "-P", os.path.abspath(__file__), "--", CHILD,
           os.path.join(out, "addon-plan.json")], env, os.path.join(out, "addon-child.log"))
check(res.returncode == 0 and os.path.isfile(plan["results"]),
      f"the child Blender ran (exit {res.returncode}): {(res.stdout + res.stderr)[-800:]}")
with open(plan["results"], encoding="utf-8") as stream:
    results = json.load(stream)
check(results["installed"], "the operator runs from the installed zip, not from this checkout")
failed = []
for (label, reader, _, _, expected), got in zip(CASES, results["cases"]):
    if expected == "ok":
        good = got.get("status") == ["FINISHED"] and got["objects"] > 0
    else:
        message = got.get("error", "")
        good = (message.startswith("RuntimeError") and "Traceback" not in message and got["objects"] == 0
                and all(word in message for word in expected))
    if not good:
        failed.append(f"{label}: {got}")
    checks += 1
check(not failed, "installed importer:\n  " + "\n  ".join(failed))
for name in ("kz3-files", "kz3-archive", "hd"):
    check(os.path.isdir(tex(name)) and os.listdir(tex(name)), f"textures written to the chosen folder {name}")

dialog = results["dialog"]
check("error" not in dialog, f"dialog state: {dialog.get('error')}")
check({"rc.level:game", "rc.level:texture_dir", "kz3.level:rtti", "kz3.level:entry", "kz3.level:shared",
       "kz3.level:textures", "rc.collision:game"} <= set(dialog["rows"]), f"dialog rows {dialog['rows']}")
check(len(dialog["problems_unset"]) == 1 and "needs option game" in dialog["problems_unset"][0],
      f"the dialog names the missing game, and only that (another reader's row does not count) {dialog}")
check(dialog["choice_writes_value"] == "rc3" and dialog["choice_reads_value"] == "rc2",
      f"the profile list reads and writes the option ({dialog})")
check(dialog["problems_set"] == [], f"no problems once game is set ({dialog['problems_set']})")
fields = {(row[1], row[2], row[3]) for row in dialog["panel_rc"] if row[0] == "prop"}
check({("game", "choice", "Game (required)"), ("texture_dir", "folder", "Texture folder"),
       ("level", "value", "Level"), ("debug_dat", "file", "Level DEBUG.DAT")} <= fields, f"R&C panel fields {fields}")
labels = [row[1] for row in dialog["panel_rc"] if row[0] == "label"]
check(any("needs option game" in text for text in labels) and any("rc1" in text for text in labels),
      f"the R&C panel shows the missing game and the option help ({labels})")
fields = {(row[1], row[2], row[3]) for row in dialog["panel_kz3"] if row[0] == "prop"}
check({("rtti", "file", "RTTI schema (required)"), ("entry", "value", "Archive entry (required)"),
       ("shared", "value", "Shared cores"), ("textures", "folder", "Texture folder"),
       ("occluders", "choice", "Occluders")} <= fields, f"KZ3 panel fields for an archive {fields}")
check(dialog["file_writes_value"] == "/somewhere/rtti.json"
      and dialog["folder_writes_value"] == "/somewhere/textures", f"path fields write the option ({dialog})")

# The headless CLI: the same mistakes, and a malformed input, exit 2 with a one-line message and no traceback.
cli = [blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P",
       os.path.join(ROOT, "spindle", "core", "cli.py"), "--", "read"]
CLI = [
    ("rc.level", hd_level, {}, ["game"]),
    ("rc.hd_actor", hd_actor, {}, ["game"]),
    ("rc.actor", later_actor, {}, ["game"]),
    ("rc.collision", collision, {}, ["game"]),
    ("rc.level", hd_level, {"game": "rc9"}, ["rc9"]),
    ("rc.level", hd_level, {"game": "rc1", "texture_folder": tex("x")}, ["texture_folder"]),
    ("kz3.level", core, {}, ["rtti"]),
    ("kz3.level", archive, {"rtti": rtti}, ["entry"]),
    ("rc.level", broken, {"game": "tods", "texture_dir": tex("broken")}, ["rc.level"]),
]
cli_home = os.path.join(out, "cli-home")
os.makedirs(cli_home, exist_ok=True)
cli_env = {k: v for k, v in os.environ.items() if k != "SPINDLE_KZ3_RTTI"}
cli_env["HOME"] = cli_home


def spindle_traceback(text):
    """A Python traceback through Spindle's own code (Blender's bundled add-ons may print unrelated ones)."""
    return "script failed" in text or any(line.strip().startswith("File ") and
                                          os.sep + "spindle" + os.sep in line for line in text.splitlines())


for n, (reader, path, options, words) in enumerate(CLI):
    args = [a for k, v in options.items() for a in ("--option", f"{k}={v}")]
    res = run(cli + [reader, path, os.path.join(out, f"cli-bad-{n}.glb")] + args, cli_env,
              os.path.join(out, f"cli-bad-{n}.log"))
    text = res.stdout + res.stderr
    check(res.returncode == 2 and not spindle_traceback(text) and all(w in text for w in words)
          and not os.path.exists(os.path.join(out, f"cli-bad-{n}.glb")),
          f"cli read {reader} {options}: exit {res.returncode}, expected 2 without a traceback:\n{text[-800:]}")
res = run(cli + ["rc.level", hd_level, os.path.join(out, "cli-rc1.glb"), "--option", "game=rc1", "--option",
                 f"texture_dir={tex('cli')}"], cli_env, os.path.join(out, "cli-rc1.log"))
check(res.returncode == 0 and os.path.isfile(os.path.join(out, "cli-rc1.glb")),
      f"cli read rc.level with game set: exit {res.returncode}")
print(f"blender add-on: PASS ({checks} checks)")
