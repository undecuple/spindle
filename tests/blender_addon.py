"""Headless Blender test of the installed add-on and of the CLI's answers to bad reader options.

    blender -b --factory-startup --python-exit-code 1 -P tests/blender_addon.py -- OUT_FOLDER

Builds the extension zip with Blender's own builder, installs it into a throwaway Blender profile under OUT_FOLDER,
and, in a second Blender running from that profile, imports synthetic R&C and Killzone 3 files through the installed
File > Import > Game file operator (spindle.import_game): every R&C reader with its game profile, and both Killzone 3
input forms (loose core with the RTTI schema, archive with its entry). Without a required option, or with a bad one,
the operator must refuse with a message naming the option, and build nothing. The dialog's side panel is drawn into
a recording layout: every option's full label on its own line, file and folder options as plain text with the
use-selection button (a path field's own browse button cannot open inside the import browser), and help and problem
text wrapped to the panel's width; the use-selection button runs against a stand-in file browser. Then the headless
CLI must answer the same mistakes, a malformed input and an archive with damaged compressed blocks, with exit
code 2 and no traceback.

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
        # The panel itself: draw() into a layout that records what it shows (there is no window in the background),
        # in a side panel of a given width.
        game.value = ""
        dialog["panel_rc"] = draw(ui, props, "rc.level", plan["cases"][0]["input"], 300)
        dialog["panel_kz3"] = draw(ui, props, "kz3.level", plan["kz3_archive"], 300)
        dialog["panel_widths"] = {f"{width}@{scale}": draw(ui, props, "rc.level", plan["cases"][0]["input"], width,
                                                           scale)
                                  for width, scale in ((200, 1.0), (300, 1.0), (600, 1.0), (600, 2.0))}
    except Exception as error:  # noqa: BLE001 - reported to the parent as a failed check
        dialog["error"] = f"{type(error).__name__}: {error}"
    results["dialog"] = dialog
    # The button next to a path field: it copies the file browser's selection into its row.
    try:
        results["from_browser"] = from_browser(ui, props, plan["browse"])
    except Exception as error:  # noqa: BLE001 - reported to the parent as a failed check
        results["from_browser"] = {"error": f"{type(error).__name__}: {error}"}
    with open(plan["results"], "w", encoding="utf-8") as stream:
        json.dump(results, stream, indent=1)


class Recorder:
    """A stand-in for a Blender UILayout that records the fields, buttons and labels draw() puts in it, in order:
    ["prop", option, property, text, subtype], ["operator", id, text, {its properties}], ["label", text, icon]."""
    def __init__(self, shown):
        self.shown, self.alert = shown, False

    def prop(self, data, name, text=None):
        subtype = data.bl_rna.properties[name].subtype if hasattr(data, "bl_rna") else ""
        self.shown.append(["prop", getattr(data, "name", ""), name, text, subtype])

    def operator(self, idname, text=None, icon="NONE"):
        import types
        button = types.SimpleNamespace()
        self.shown.append(["operator", idname, text, button])
        return button

    def label(self, text="", icon="NONE"):
        self.shown.append(["label", text, icon])

    def column(self, align=False):
        return self

    def row(self, align=False):
        return self

    def box(self):
        return self


def draw(ui, props, reader, filepath, width, scale=1.0):
    """What the import panel shows for this reader and input, drawn into a side panel width pixels wide."""
    import types
    shown = []
    panel = types.SimpleNamespace(layout=Recorder(shown), reader=reader, filepath=filepath, rows=props.rows,
                                  options=props.options, from_dialog=True, show_help=True)
    context = types.SimpleNamespace(region=types.SimpleNamespace(width=width),
                                    preferences=types.SimpleNamespace(system=types.SimpleNamespace(ui_scale=scale)))
    ui.SPINDLE_OT_import_game.draw(panel, context)
    return [item[:3] + [vars(item[3])] if item[0] == "operator" else item for item in shown]


def from_browser(ui, props, browse):
    """Run the use-selection button's operator against a file browser that stands in for the import one: its
    space_data has the running import operator (props) and the browser's directory and selected file."""
    import types
    cls = ui.SPINDLE_OT_import_option_from_browser
    rows = {(i.reader, i.name): i for i in props.rows}
    results = {"paths": {f"{kind}|{d}|{f}": ui.browser_path(kind, d, f)
                         for kind, d, f in (("file", browse["dir"], "a.bin"), ("file", browse["dir"], ""),
                                            ("file", browse["dir"], "missing.bin"), ("file", browse["dir"], "sub"),
                                            ("folder", browse["dir"], ""), ("folder", browse["dir"], "sub"),
                                            ("folder", browse["dir"], "a.bin"))}}
    reports = []

    def run(reader, option, directory, filename, space="FILE_BROWSER", active=None):
        rows[reader, option].value = "unchanged"
        context = types.SimpleNamespace(area=None, active_file=active and types.SimpleNamespace(relative_path=active),
                                        space_data=types.SimpleNamespace(
            type=space, active_operator=props, params=types.SimpleNamespace(directory=directory, filename=filename)))
        self = types.SimpleNamespace(reader=reader, option=option, report=lambda kind, text: reports.append(text),
                                     _import_operator=cls._import_operator)
        status = sorted(cls.execute(self, context)) if cls.poll(context) else "poll refused"
        return [status, rows[reader, option].value]

    directory = os.fsencode(browse["dir"])  # the browser's directory is a byte string
    results["file"] = run("kz3.level", "rtti", directory, "a.bin")
    results["file_unselected"] = run("kz3.level", "rtti", directory, "")
    results["folder"] = run("kz3.level", "textures", directory, "")
    results["folder_selected"] = run("rc.level", "texture_dir", directory, "sub")
    # A click on a list entry sets the browser's active file; a click on a folder leaves params.filename as it was.
    results["folder_clicked"] = run("rc.level", "texture_dir", directory, "a.bin", active="sub")
    results["file_clicked"] = run("kz3.level", "rtti", directory, "", active="a.bin")
    results["file_folder_clicked"] = run("kz3.level", "rtti", directory, "a.bin", active="sub")
    results["other_space"] = run("kz3.level", "rtti", directory, "a.bin", space="VIEW_3D")
    results["tooltips"] = [cls.description(None, types.SimpleNamespace(reader="kz3.level", option=o))
                           for o in ("rtti", "textures")]
    results["reports"] = reports
    return results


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
corrupt = test_rc_actors.cache(os.path.join(source("corrupt"), "level_cached.psarc"))
fx.corrupt_blocks(corrupt)  # its compressed blocks damaged: zlib refuses them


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

browse = source("browse")  # what the stand-in file browser shows: a file and a folder
os.makedirs(os.path.join(browse, "sub"), exist_ok=True)
with open(os.path.join(browse, "a.bin"), "wb") as stream:
    stream.write(b"\0")
plan = {"profile": profile, "results": os.path.join(out, "addon-results.json"), "kz3_archive": archive,
        "browse": {"dir": browse + os.sep}, "cases":[{"reader": r, "input": i, "options": o} for _, r, i, o, _ in CASES]}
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


def fields(panel, reader):
    """Each option the panel shows, in order: (its label line, the property its field edits, whether a
    use-selection button for this reader and option follows the field)."""
    shown = []
    for n, item in enumerate(panel):
        if item[0] == "prop" and item[1] and n > 0 and panel[n - 1][0] == "label":
            after = panel[n + 1] if n + 1 < len(panel) else []
            button = (after[:2] == ["operator", "spindle.import_option_from_browser"]
                      and after[3] == {"reader": reader, "option": item[1]})
            shown.append((item[1], panel[n - 1][1], item[2], button))
    return shown


rc_fields = fields(dialog["panel_rc"], "rc.level")
check({("game", "Game (required)", "choice", False), ("texture_dir", "Texture folder", "value", True),
       ("level", "Level", "value", False), ("debug_dat", "Level DEBUG.DAT", "value", True)} <= set(rc_fields),
      f"R&C panel: each option's full label on its own line above its field, paths as text plus the use-selection "
      f"button {rc_fields}")
kz3_fields = fields(dialog["panel_kz3"], "kz3.level")
check({("rtti", "RTTI schema (required)", "value", True), ("entry", "Archive entry (required)", "value", False),
       ("shared", "Shared cores", "value", False), ("textures", "Texture folder", "value", True),
       ("occluders", "Occluders", "choice", False)} <= set(kz3_fields), f"KZ3 panel fields for an archive {kz3_fields}")
props = [item for panel in ("panel_rc", "panel_kz3") for item in dialog[panel] if item[0] == "prop" and item[1]]
check(props and all(item[3] == "" and item[4] not in ("FILE_PATH", "DIR_PATH") for item in props),
      f"option fields carry no label of their own and no path subtype (its browse button cannot open in the "
      f"import browser) {props}")
labels = [row[1] for row in dialog["panel_rc"] if row[0] == "label"]
check(any("needs option game" in text for text in labels) and any("rc1" in text for text in labels),
      f"the R&C panel shows the missing game and the option help ({labels})")
check(dialog["file_writes_value"] == "/somewhere/rtti.json"
      and dialog["folder_writes_value"] == "/somewhere/textures", f"path fields write the option ({dialog})")
# Wrapped help and problem lines fit the side panel's width at its interface scale: Blender cuts a wider line off
# with an ellipsis. At most 7 pixels a character (the interface font's widest average) after a 24-pixel margin,
# 46 with an icon.
counts = {}
for key, panel in dialog["panel_widths"].items():
    width, scale = (float(part) for part in key.split("@"))
    texts = [row[1] for row in panel if row[0] == "label" and row[2] != "NONE"]
    check(texts and all(len(text) * 7 * scale + 46 * scale <= width for text in texts),
          f"help and problem lines fit a panel {width:g} px wide at scale {scale:g}: "
          f"{[t for t in texts if len(t) * 7 * scale + 46 * scale > width]}")
    counts[key] = (len(texts), max(len(text) for text in texts))
check(counts["200@1.0"][0] > counts["300@1.0"][0] > counts["600@1.0"][0] and counts["600@1.0"][1] > 48
      and counts["600@2.0"][0] > counts["600@1.0"][0], f"wrapping follows the panel's width and scale {counts}")

browser = results["from_browser"]
check("error" not in browser, f"use-selection button: {browser.get('error')}")
here = browse + os.sep
check(browser["paths"] == {f"file|{here}|a.bin": os.path.join(browse, "a.bin"), f"file|{here}|": None,
                           f"file|{here}|missing.bin": None, f"file|{here}|sub": None,
                           f"folder|{here}|": here, f"folder|{here}|sub": os.path.join(browse, "sub"),
                           f"folder|{here}|a.bin": here}, f"browser_path {browser['paths']}")
check(browser["file"] == [["FINISHED"], os.path.join(browse, "a.bin")]
      and browser["folder"] == [["FINISHED"], here]
      and browser["folder_selected"] == [["FINISHED"], os.path.join(browse, "sub")]
      and browser["folder_clicked"] == [["FINISHED"], os.path.join(browse, "sub")]
      and browser["file_clicked"] == [["FINISHED"], os.path.join(browse, "a.bin")],
      f"the button fills its own row from the browser's selection {browser}")
check(browser["file_unselected"] == [["CANCELLED"], "unchanged"] and browser["reports"]
      and browser["file_folder_clicked"] == [["CANCELLED"], "unchanged"]
      and browser["other_space"] == ["poll refused", "unchanged"],
      f"without a selected file, or outside the import browser, the button changes nothing {browser}")
check(browser["tooltips"][0] == "Use the file selected in the browser" and "folder" in browser["tooltips"][1],
      f"the button's tooltips {browser['tooltips']}")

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
    ("rc.actor", corrupt, {"game": "a4o", "texture_dir": tex("corrupt")}, ["rc.actor", "Corrupt PSARC zlib block"]),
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

# An output the CLI can't write (the colour sidecar, the --record file) is an export failure: exit 1 with a one-line
# message and no traceback, never the exit 2 of bad arguments or input. Bad options with an unwritable record still
# exit 2 in one line. The sidecar's and the record's paths are taken by folders (no permissions needed); a read-only
# output folder is checked too where permissions apply (not as root). The failed exports go in refusals/, which the
# glTF validator skips.
import fixture  # noqa: E402

scene_json = fixture.write(source("scene"))
refusals = os.path.join(out, "refusals")
taken = os.path.join(refusals, "cli-taken")
os.makedirs(os.path.join(taken, "out.instance-colors.bin", "keep"), exist_ok=True)
record_dir = os.path.join(refusals, "cli-record-folder")
os.makedirs(record_dir, exist_ok=True)
read_only = os.path.join(refusals, "cli-read-only")
os.makedirs(read_only, exist_ok=True)
cli_scene = cli[:-1] + ["scene"]
WRITE = [
    ("sidecar path taken", cli_scene + [scene_json, os.path.join(taken, "out.glb")], 1,
     ["export failed", "out.instance-colors.bin"]),
    ("record path taken", cli + ["rc.collision", collision, os.path.join(refusals, "cli-rec.glb"), "--option",
                                 "game=tods", "--record", record_dir], 1, ["export failed", "cli-record-folder"]),
    ("bad options, record path taken", cli + ["rc.collision", collision, os.path.join(refusals, "cli-rec-bad.glb"),
                                              "--record", record_dir], 2, ["needs option game", "cli-record-folder"]),
]
if hasattr(os, "geteuid") and os.geteuid() != 0:  # POSIX permissions, not root
    WRITE.append(("read-only output folder", cli_scene + [scene_json, os.path.join(read_only, "out.glb")], 1,
                  ["export failed", "cli-read-only"]))
os.chmod(read_only, 0o555)
try:
    for n, (label, cmd, code, words) in enumerate(WRITE):
        res = run(cmd, cli_env, os.path.join(out, f"cli-write-{n}.log"))
        text = res.stdout + res.stderr
        check(res.returncode == code and not spindle_traceback(text) and all(w in text for w in words),
              f"cli {label}: exit {res.returncode}, expected {code} in one line naming {words}, without a "
              f"traceback:\n{text[-800:]}")
finally:
    os.chmod(read_only, 0o755)

# A scene naming a texture file it can't have (missing, a folder, a file that can't be read) is bad input: exit 2
# before the build, in one line naming the file and the material slot that uses it, and no .glb. The same check runs
# on a reader's scene (a stand-in reader, registered before the CLI loads the real ones). A texture that disappears
# after the check, while the build loads it (the check skipped to stand in for the race), is a build failure: exit 1
# in one line. The unreadable file is checked only where permissions apply (not as root).
tex_cases = os.path.join(refusals, "cli-textures")
os.makedirs(os.path.join(tex_cases, "folder.png"), exist_ok=True)
fixture.png(os.path.join(tex_cases, "fine.png"))
fixture.png(os.path.join(tex_cases, "locked.png"))


def texture_scene(name, path, slot=False):
    """One quad whose material uses texture 1 (at `path`) as its base colour, or through a named emission slot."""
    material = {"name": "wall", "base_color": [1, 1, 1, 1]}
    if slot:
        material.update(base_color_texture=0, textures=[{"texture": 1, "role": "emission", "name": "glow"}])
    else:
        material["base_color_texture"] = 1
    scene = {"schema": "spindle/scene", "version": 1, "name": name,
             "textures": [{"name": "fine", "path": "fine.png"}, {"name": "bad", "path": path}],
             "materials": [material],
             "meshes": [{"name": "quad", "positions": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                         "faces": [[0, 1, 2, 3]], "uvs": [[[0, 0], [1, 0], [1, 1], [0, 1]]], "face_materials": [0]}],
             "objects": [{"name": "quad", "mesh": 0}]}
    json_path = os.path.join(tex_cases, f"{name}.json")
    with open(json_path, "w", encoding="utf-8") as stream:
        json.dump(scene, stream, indent=1)
    return json_path


def cli_driver(argv, skip_check=False, reader=False):
    """The CLI's main() in Blender, optionally with a stand-in reader `test.scene` (it returns the scene file it is
    given) or with the texture check skipped."""
    code = [f"import sys; sys.path.insert(0, {ROOT!r})", "from spindle.core import cli, registry, schema"]
    if reader:
        code.append("registry.registry.add(registry.Reader(id='test.scene', title='test', label='Scene file', "
                    "read=lambda path, options: __import__('json').load(open(path)), extensions=('.json',)))")
    if skip_check:
        code.append("schema.check_textures = lambda scene, folder: scene")
    code.append(f"sys.exit(cli.main({argv!r}))")
    return [blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", "\n".join(code)]


missing_json = texture_scene("missing", "missing.png")
missing = os.path.join(tex_cases, "missing.png")
used = 'materials[0] "wall" base_color_texture'
# (label, command, the .glb it must not write, expected exit, words the one line must hold)
TEXTURES = [
    ("missing texture", cli_scene + [missing_json, os.path.join(tex_cases, "missing.glb")],
     os.path.join(tex_cases, "missing.glb"), 2, ['textures[1] "bad"', missing, "no such file", used]),
    ("missing texture in a named slot", cli_scene + [texture_scene("slot", "missing.png", slot=True),
                                                     os.path.join(tex_cases, "slot.glb")],
     os.path.join(tex_cases, "slot.glb"), 2, [missing, "no such file", 'materials[0] "wall" textures[0] "glow"']),
    ("texture path is a folder", cli_scene + [texture_scene("folder", "folder.png"),
                                              os.path.join(tex_cases, "folder.glb")],
     os.path.join(tex_cases, "folder.glb"), 2, [os.path.join(tex_cases, "folder.png"), "is a folder", used]),
    ("reader's scene names a missing texture",
     cli_driver(["read", "test.scene", missing_json, os.path.join(tex_cases, "read.glb")], reader=True),
     os.path.join(tex_cases, "read.glb"), 2, [missing, "no such file", used]),
    ("texture gone after the check",
     cli_driver(["scene", missing_json, os.path.join(tex_cases, "gone.glb")], skip_check=True),
     os.path.join(tex_cases, "gone.glb"), 1, ["export failed", 'texture "bad"', missing]),
]
if hasattr(os, "geteuid") and os.geteuid() != 0:  # POSIX permissions, not root
    TEXTURES.append(("texture can't be read", cli_scene + [texture_scene("locked", "locked.png"),
                                                           os.path.join(tex_cases, "locked.glb")],
                     os.path.join(tex_cases, "locked.glb"), 2,
                     [os.path.join(tex_cases, "locked.png"), "can't be read", used]))
os.chmod(os.path.join(tex_cases, "locked.png"), 0)
try:
    for n, (label, cmd, glb, code, words) in enumerate(TEXTURES):
        res = run(cmd, cli_env, os.path.join(out, f"cli-texture-{n}.log"))
        text = res.stdout + res.stderr
        lines = [line for line in text.splitlines() if line.startswith("spindle:")]
        check(res.returncode == code, f"cli {label}: exit {res.returncode}, expected {code}:\n{text[-800:]}")
        check(not spindle_traceback(text), f"cli {label}: a traceback:\n{text[-800:]}")
        check(len(lines) == 1 and all(w in lines[0] for w in words),
              f"cli {label}: expected one line naming {words}, got {lines}")
        check(not os.path.exists(glb), f"cli {label}: wrote {glb}")
finally:
    os.chmod(os.path.join(tex_cases, "locked.png"), 0o644)
print(f"blender add-on: PASS ({checks} checks)")
