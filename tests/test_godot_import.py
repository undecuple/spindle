"""tests/godot_import.py, the Godot import step, as a process: it keeps Blender and Godot out of the user's own
settings, starts from a clean slate in a reused output folder while deleting only what it made there and never
following a link, reads Godot's import results, and stops its children on a timeout or a signal, even when a signal
arrives during a stop. Stand-ins for Blender and Godot make it fast and Blender-free; one test runs the real Godot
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
PRIVATE = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "PYTHONUSERBASE")
BLENDER_VARS = ("BLENDER_USER_CONFIG", "BLENDER_USER_SCRIPTS", "BLENDER_USER_RESOURCES", "BLENDER_USER_EXTENSIONS",
                "BLENDER_USER_DATAFILES")
MARK = ".spindle-godot-import"
SIDECAR = "core.crate_1.colors.bin"

# A stand-in for Blender: records the home and XDG folders it was given, then writes a tiny valid GLB (one node) to
# the .glb argument. FAKE_BLENDER=sleep sleeps instead (writing its PID first), stubborn does too but ignores SIGTERM;
# badbytes prints undecodable output and fails.
FAKE_BLENDER = r'''
import json, os, signal, struct, sys, time
record = os.environ["FAKE_RECORD"]
with open(os.path.join(record, "blender-env.jsonl"), "a") as f:
    f.write(json.dumps({k: os.environ.get(k) for k in %(keys)r}) + "\n")
mode = os.environ.get("FAKE_BLENDER", "")
if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if mode in ("sleep", "stubborn"):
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


def no_core():
    """preexec for the processes these tests signal: no core file, should a SIGQUIT ever end one."""
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def kill_group(pgid):
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def write_tool(path, body):
    with open(path, "w") as f:
        f.write(f"#!{sys.executable}\n" + body % {"keys": PRIVATE + BLENDER_VARS})
    os.chmod(path, 0o755)


@unittest.skipIf(os.name == "nt", "stand-in tools are scripts with a #! line, and the signals are POSIX ones")
class StepCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="spindle-godot-step-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        j = lambda *p: os.path.join(self.tmp, *p)  # noqa: E731
        self.bin, self.record, self.decoy, self.out = j("bin"), j("record"), j("decoy"), j("out")
        decoys = {k: j("decoy", k.lower()) for k in PRIVATE + BLENDER_VARS}
        for d in (self.bin, self.record, self.out) + tuple(decoys.values()):
            os.makedirs(d)
        write_tool(j("bin", "blender"), FAKE_BLENDER)
        write_tool(j("bin", "godot"), FAKE_GODOT)
        self.result = default_result()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("FAKE_", "SPINDLE_GODOT"))}
        self.env.update(decoys, PATH=self.bin + os.pathsep + os.environ.get("PATH", ""),
                        SPINDLE_GODOT=j("bin", "godot"), FAKE_RECORD=self.record, FAKE_RESULT=j("result.json"))

    def start(self, **extra):
        with open(self.env["FAKE_RESULT"], "w") as f:
            json.dump(self.result, f)
        proc = subprocess.Popen([sys.executable, SCRIPT, self.out], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=dict(self.env, **extra), start_new_session=True, cwd=self.tmp,
                                preexec_fn=no_core)
        # After the test's own checks: anything the step left in the session this test started, so no sleeper
        # outlives the test.
        self.addCleanup(kill_group, proc.pid)
        return proc

    def finish(self, proc, timeout=120):
        try:
            data, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_group(proc.pid)  # the session this test started; the leader is still running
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
                for key in BLENDER_VARS:
                    self.assertIsNone(env[key], f"{tool} ran with {key}={env[key]}")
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
        print(f"\ntest_godot_import: the real Godot ({godot}) imported the stand-in scenes and wrote nothing in the "
              "decoy home folders", file=sys.stderr)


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


    def test_a_folder_remade_after_the_mark_is_refused_and_kept(self):
        self.step()
        project = os.path.join(self.out, "project")
        shutil.rmtree(project)  # inside this test's own temporary folder
        os.makedirs(project)
        with open(os.path.join(project, "keep.txt"), "w") as f:
            f.write("someone else's")
        rc, text = self.step()
        self.assertEqual(rc, 2, text[-3000:])
        self.assertTrue(os.path.isfile(os.path.join(project, "keep.txt")))

    def test_a_forged_or_foreign_mark_is_refused(self):
        project = os.path.join(self.out, "project")
        os.makedirs(project)
        with open(os.path.join(project, "keep.txt"), "w") as f:
            f.write("someone else's")
        st = os.lstat(project)
        for name, body in (("wrong inode", {"tool": "spindle-godot-import", "made": {"project": [st.st_dev, 1]}}),
                           ("no record", {"tool": "spindle-godot-import", "made": {}}),
                           ("another tool", {"tool": "other", "made": {"project": [st.st_dev, st.st_ino]}}),
                           ("not JSON", None)):
            with self.subTest(mark=name):
                with open(os.path.join(self.out, MARK), "w") as f:
                    f.write("not json" if body is None else json.dumps(body))
                rc, text = self.step()
                self.assertEqual(rc, 2, text[-3000:])
                self.assertTrue(os.path.isfile(os.path.join(project, "keep.txt")))

    def test_a_mark_that_is_a_link_or_a_folder_is_refused(self):
        decoy = os.path.join(self.tmp, "decoy-mark")
        with open(decoy, "w") as f:
            f.write("keep me")
        os.symlink(decoy, os.path.join(self.out, MARK))
        rc, text = self.step()
        self.assertEqual(rc, 2, text[-3000:])
        with open(decoy) as f:
            self.assertEqual(f.read(), "keep me")
        os.remove(os.path.join(self.out, MARK))  # the link this test made
        os.makedirs(os.path.join(self.out, MARK))
        rc, text = self.step()
        self.assertEqual(rc, 2, text[-3000:])

    def test_links_are_refused(self):
        real = os.path.join(self.tmp, "real")
        os.makedirs(real)
        with open(os.path.join(real, "keep.txt"), "w") as f:
            f.write("keep me")
        for case in ("out is a link", "out's parent is a link", "src is a link", "project is a link"):
            with self.subTest(case=case):
                base = os.path.join(self.tmp, case.replace(" ", "-").replace("'", ""))
                os.makedirs(base)
                if case == "out is a link":
                    out = os.path.join(base, "out")
                    os.symlink(real, out)
                elif case == "out's parent is a link":
                    os.symlink(self.tmp, os.path.join(base, "up"))
                    out = os.path.join(base, "up", "real")
                else:
                    out = os.path.join(base, "out")
                    self.out = out
                    self.step()  # a first run makes the mark
                    folder = os.path.join(out, case.split()[0])
                    shutil.rmtree(folder)  # inside this test's own temporary folder
                    os.symlink(real, folder)
                self.out = out
                rc, text = self.step()
                self.assertEqual(rc, 2, text[-3000:])
                self.assertEqual(os.listdir(real), ["keep.txt"])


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

    def blender_pid(self, proc):
        pidfile = os.path.join(self.record, "blender.pid")
        end = time.monotonic() + 60
        while not os.path.isfile(pidfile) and time.monotonic() < end and proc.poll() is None:
            time.sleep(0.05)
        self.assertTrue(os.path.isfile(pidfile), "the stand-in Blender never started")
        with open(pidfile) as f:
            return int(f.read())

    def test_a_signal_during_a_timeout_stop_waits_for_the_kill(self):
        proc = self.start(FAKE_BLENDER="stubborn", SPINDLE_GODOT_IMPORT_TIMEOUT="1")
        child = self.blender_pid(proc)
        time.sleep(4)  # the timeout (1 s) has asked it to end, and it ignores that; the kill is due at 11 s
        os.kill(proc.pid, signal.SIGTERM)
        rc, text = self.finish(proc, 60)
        self.assertEqual(rc, 128 + signal.SIGTERM, text[-3000:])
        self.assertTrue(gone_within([child], 5), "a signal during the stop left the stubborn Blender running")

    def test_stop_signals_stop_the_child(self):
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT):
            with self.subTest(signal=sig.name):
                pidfile = os.path.join(self.record, "blender.pid")
                if os.path.exists(pidfile):
                    os.remove(pidfile)
                proc = self.start(FAKE_BLENDER="sleep")
                child = self.blender_pid(proc)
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
