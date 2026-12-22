"""tests/godot_import.py, the Godot import step, as a process: it keeps Blender and Godot out of the user's own
settings, starts from a clean slate in a reused output folder, reads Godot's import results, and stops its children
on a timeout or a signal. Stand-ins for Blender and Godot make it fast and Blender-free; one test runs the real Godot
when there is one ($SPINDLE_GODOT or godot on PATH). Every home and XDG folder in these runs is a decoy under a
temporary folder: no test points any of them at a real user folder. Standard library only."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "godot_import.py")
PRIVATE = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME")
SIDECAR = "core.crate_1.colors.bin"

# A stand-in for Blender: records the home and XDG folders it was given, then writes a tiny valid GLB (one node) to
# the .glb argument. FAKE_BLENDER=sleep sleeps instead (writing its PID first); badbytes prints undecodable output and
# fails.
FAKE_BLENDER = r'''
import json, os, struct, sys, time
record = os.environ["FAKE_RECORD"]
with open(os.path.join(record, "blender-env.jsonl"), "a") as f:
    f.write(json.dumps({k: os.environ.get(k) for k in %(keys)r}) + "\n")
mode = os.environ.get("FAKE_BLENDER", "")
if mode == "sleep":
    with open(os.path.join(record, "blender.pid.tmp"), "w") as f:
        f.write(str(os.getpid()))
    os.replace(os.path.join(record, "blender.pid.tmp"), os.path.join(record, "blender.pid"))
    time.sleep(30)
    sys.exit(1)
if mode == "badbytes":
    sys.stdout.buffer.write(b"\xff\xfe not text\n")
    sys.exit(1)
out = next(a for a in sys.argv if a.endswith(".glb"))
doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": "n"}]}
js = json.dumps(doc).encode()
js += b" " * (-len(js) %% 4)
with open(out, "wb") as f:
    f.write(struct.pack("<III", 0x46546C67, 2, 20 + len(js)) + struct.pack("<II", len(js), 0x4E4F534A) + js)
'''

# A stand-in for Godot: --import writes each GLB's .import file the way Godot 4.7 does (FAKE_GODOT=invalid: the
# valid=false a failed import leaves); --script prints the result in $FAKE_RESULT (badbytes: after undecodable noise).
FAKE_GODOT = r'''
import json, os, sys
args = sys.argv[1:]
project = args[args.index("--path") + 1]
with open(os.path.join(os.environ["FAKE_RECORD"], "godot-env.jsonl"), "a") as f:
    f.write(json.dumps({k: os.environ.get(k) for k in %(keys)r}) + "\n")
mode = os.environ.get("FAKE_GODOT", "")
if "--import" in args:
    for name in sorted(os.listdir(project)):
        if not name.endswith(".glb"):
            continue
        dest = ".godot/imported/" + name + "-0.scn"
        if mode == "invalid":
            text = '[remap]\n\nimporter="scene"\nvalid=false\n\n[deps]\n\nsource_file="res://%%s"\n' %% name
        else:
            os.makedirs(os.path.join(project, ".godot", "imported"), exist_ok=True)
            open(os.path.join(project, dest), "wb").close()
            text = ('[remap]\n\nimporter="scene"\npath="res://%%s"\n\n[deps]\n\nsource_file="res://%%s"\n'
                    'dest_files=["res://%%s"]\n' %% (dest, name, dest))
        with open(os.path.join(project, name + ".import"), "w") as f:
            f.write(text)
    sys.exit(0)
if mode == "badbytes":
    sys.stdout.buffer.write(b"\xff\xfe noise\n")
    sys.stdout.buffer.flush()
with open(os.environ["FAKE_RESULT"]) as f:
    print("SPINDLE_GODOT " + f.read().strip())
'''


def root(name):
    return {"path": ".", "class": "Node3D", "name": name, "meta": {}}


def mesh(path, mesh_id, extras=None):
    return {"path": path, "class": "MeshInstance3D", "name": path.rsplit("/", 1)[-1],
            "meta": {"extras": extras} if extras else {}, "mesh": mesh_id, "skin": False, "skin_binds": 0,
            "skeleton": ""}


def default_result():
    """What godot_check.gd prints, cut down: crate.1 names a colour sidecar the stand-in Blender never writes."""
    return {
        "core.glb": {"nodes": [root("core"), mesh("crate_0", "1", {"kind": "crate", "id": 0}),
                               mesh("crate_1", "1", {"spindle_instance_colors": {"file": SIDECAR}}),
                               mesh("crate_2", "2")], "animations": {}},
        "timing.glb": {"nodes": [root("timing")], "animations": {}},
        "kz3.glb": {"nodes": [root("kz3"), {"path": "level", "class": "Node3D", "name": "level", "meta": {}}],
                    "animations": {}},
        "rc1.glb": {"nodes": [root("rc1")], "animations": {}},
    }


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a zombie still answers kill 0, but it has exited
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def gone_within(pids, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not any(alive(p) for p in pids):
            return True
        time.sleep(0.1)
    return not any(alive(p) for p in pids)


def write_tool(path, body):
    with open(path, "w") as f:
        f.write(f"#!{sys.executable}\n" + body % {"keys": PRIVATE})
    os.chmod(path, 0o755)


@unittest.skipIf(os.name == "nt", "stand-in tools are scripts with a #! line, and the signals are POSIX ones")
class StepCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="spindle-godot-step-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        j = lambda *p: os.path.join(self.tmp, *p)  # noqa: E731
        self.bin, self.record, self.decoy, self.out = j("bin"), j("record"), j("decoy"), j("out")
        for d in (self.bin, self.record, self.out) + tuple(j("decoy", s) for s in ("home", "config", "data", "cache")):
            os.makedirs(d)
        write_tool(j("bin", "blender"), FAKE_BLENDER)
        write_tool(j("bin", "godot"), FAKE_GODOT)
        self.result = default_result()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("FAKE_", "SPINDLE_GODOT"))}
        self.env.update(PATH=self.bin + os.pathsep + os.environ.get("PATH", ""), SPINDLE_GODOT=j("bin", "godot"),
                        FAKE_RECORD=self.record, FAKE_RESULT=j("result.json"), HOME=j("decoy", "home"),
                        XDG_CONFIG_HOME=j("decoy", "config"), XDG_DATA_HOME=j("decoy", "data"),
                        XDG_CACHE_HOME=j("decoy", "cache"))

    def start(self, **extra):
        with open(self.env["FAKE_RESULT"], "w") as f:
            json.dump(self.result, f)
        return subprocess.Popen([sys.executable, SCRIPT, self.out], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=dict(self.env, **extra), start_new_session=True)

    def finish(self, proc, timeout=120):
        try:
            data, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)  # the group this test started; the leader is still running
            data, _ = proc.communicate()
            self.fail(f"godot_import.py still ran after {timeout} s:\n{data.decode('utf-8', 'replace')[-3000:]}")
        return proc.returncode, data.decode("utf-8", "replace")

    def step(self, timeout=120, **extra):
        return self.finish(self.start(**extra), timeout)

    def recorded(self, tool):
        path = os.path.join(self.record, f"{tool}-env.jsonl")
        if not os.path.isfile(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f]

    def decoy_files(self):
        return sorted(os.path.relpath(os.path.join(d, n), self.decoy) for d, _, files in os.walk(self.decoy)
                      for n in files)

    def under_out(self, path):
        out = os.path.realpath(self.out)
        return bool(path) and os.path.commonpath([os.path.realpath(path), out]) == out


class PrivateHome(StepCase):
    def test_blender_and_godot_get_a_private_home_and_xdg_folders(self):
        rc, text = self.step()
        for tool in ("blender", "godot"):
            runs = self.recorded(tool)
            self.assertTrue(runs, f"{tool} never ran:\n{text[-3000:]}")
            for env in runs:
                for key in PRIVATE:
                    self.assertTrue(self.under_out(env[key]),
                                    f"{tool} ran with {key}={env[key]}, outside the step's folder {self.out}")
        self.assertEqual(self.decoy_files(), [])

    def test_real_godot_writes_nothing_in_the_callers_xdg_folders(self):
        godot = os.environ.get("SPINDLE_GODOT") or shutil.which("godot")
        if not godot:
            self.skipTest("needs Godot 4 ($SPINDLE_GODOT or godot on PATH)")
        self.env["SPINDLE_GODOT"] = godot
        rc, text = self.step(timeout=600)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "project", "core.glb.import")),
                        f"Godot did not import the stand-in scenes:\n{text[-3000:]}")
        self.assertEqual(self.decoy_files(), [], "Godot wrote into the caller's HOME or XDG folders")


class Reuse(StepCase):
    def test_a_stale_sidecar_and_fixture_do_not_survive_a_second_run(self):
        self.step()
        stale = os.path.join(self.out, "project", SIDECAR)
        with open(stale, "wb") as f:
            f.write(b"stale")
        level = os.path.join(self.out, "src", "rc", "level0")
        self.assertTrue(os.path.isdir(level))
        with open(os.path.join(level, "stale.txt"), "w") as f:
            f.write("stale")
        rc, text = self.step()
        self.assertIn("FAIL: core.glb: crate.1's colour sidecar", text,
                      "a sidecar left by an earlier run satisfied the sidecar check")
        self.assertFalse(os.path.exists(stale))
        self.assertFalse(os.path.exists(os.path.join(level, "stale.txt")), "the R&C level was not rebuilt")

    def test_a_folder_the_step_did_not_make_is_refused_and_kept(self):
        mine = os.path.join(self.out, "project")
        os.makedirs(mine)
        with open(os.path.join(mine, "keep.txt"), "w") as f:
            f.write("someone else's")
        rc, text = self.step()
        self.assertEqual(rc, 2, text[-3000:])
        self.assertIn("did not make", text)
        self.assertTrue(os.path.isfile(os.path.join(mine, "keep.txt")))
        self.assertEqual(self.recorded("blender"), [], "it ran Blender into a folder it refused")


class Imports(StepCase):
    def test_a_failed_import_is_a_failed_check(self):
        rc, text = self.step(FAKE_GODOT="invalid")
        self.assertEqual(rc, 1, text[-3000:])
        for name in ("core.glb", "timing.glb", "kz3.glb", "rc1.glb"):
            self.assertIn(f"FAIL: Godot imported {name}", text)

    def test_a_good_import_passes_the_import_check(self):
        rc, text = self.step()
        self.assertNotIn("FAIL: Godot imported", text)


class Children(StepCase):
    def test_a_timeout_stops_the_child_and_says_so(self):
        rc, text = self.step(timeout=60, FAKE_BLENDER="sleep", SPINDLE_GODOT_IMPORT_TIMEOUT="2")
        self.assertEqual(rc, 1, text[-3000:])
        self.assertIn("timed out after 2 s", text)
        self.assertNotIn("Traceback", text)
        with open(os.path.join(self.record, "blender.pid")) as f:
            self.assertTrue(gone_within([int(f.read())], 10), "the timed-out Blender is still running")

    def test_sigterm_and_sigint_stop_the_child(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig.name):
                pidfile = os.path.join(self.record, "blender.pid")
                if os.path.exists(pidfile):
                    os.remove(pidfile)
                proc = self.start(FAKE_BLENDER="sleep")
                end = time.monotonic() + 60
                while not os.path.isfile(pidfile) and time.monotonic() < end and proc.poll() is None:
                    time.sleep(0.05)
                self.assertTrue(os.path.isfile(pidfile), "the stand-in Blender never started")
                with open(pidfile) as f:
                    child = int(f.read())
                os.kill(proc.pid, sig)
                rc, text = self.finish(proc, 60)
                self.assertEqual(rc, 128 + sig, text[-3000:])
                self.assertIn("stopped", text)
                self.assertTrue(gone_within([child], 10), f"Blender ({child}) still runs after {sig.name}")
                shutil.rmtree(self.out)
                os.makedirs(self.out)


class Logs(StepCase):
    def test_undecodable_tool_output_is_read(self):
        rc, text = self.step(FAKE_BLENDER="badbytes")
        self.assertEqual(rc, 1, text[-3000:])
        self.assertNotIn("Traceback", text)
        self.assertIn("exited 1", text)
        rc, text = self.step(FAKE_GODOT="badbytes")
        self.assertNotIn("Traceback", text)
        self.assertIn("godot import:", text.splitlines()[-1])

    def test_nodes_with_one_name_on_two_paths_are_not_collapsed(self):
        self.result["core.glb"]["nodes"].append(mesh("elsewhere/crate_0", "1", {"kind": "crate", "id": 0}))
        rc, text = self.step()
        self.assertIn("FAIL: core.glb: exactly one node named crate.0", text)


if __name__ == "__main__":
    unittest.main()
