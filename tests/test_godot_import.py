"""tests/godot_import.py, the Godot import step, as a process: it keeps Blender and Godot out of the user's own
settings, starts from a clean slate in a reused output folder while deleting only what it made there and never
following a link, reads Godot's import results, and stops its children on a timeout or a signal, even when a signal
arrives during a stop. Stand-ins for Blender and Godot make it fast and Blender-free; one test runs the real Godot
when there is one ($SPINDLE_GODOT or godot on PATH). Some tests run the step through WRAP, which changes one os,
signal or ctypes call inside the step's own process to make a race, a failure or a signal happen at a set point. Every
home and XDG folder in these runs is a decoy under a temporary folder: no test points any of them at a real user
folder. Standard library only."""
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
elif mode == "sleep":  # a TERM is recorded (blender.term), so a test can tell a stop from a kill
    def term(*_):
        open(os.path.join(record, "blender.term"), "w").close()
        sys.exit(1)
    signal.signal(signal.SIGTERM, term)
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


# Runs the step (argv: script, out) in this process after changing one call, as $FAKE_WRAP says:
#   mkdir-fails   os.mkdir of a folder named project fails (after the step cleared its folders)
#   signal-claim  a SIGTERM to the step right after it made its new src folder
#   new-taken     the name a pid-named new mark would get is already a link to $FAKE_DECOY
#   vanish        project is there at the first lstat and gone at the next ones
#   swap-mark     the mark is replaced by a copy (same text, another file) just before it is opened
#   other-uid     os.getuid() names another user
#   sigbreak      the platform has a SIGBREAK (here SIGUSR1)
#   prctl-fails   prctl returns -1
#   raise-at      SystemExit(143) at the $FAKE_AT_N-th run of the line $FAKE_AT_LINE in the step's run()
WRAP = r'''
import ctypes, linecache, os, runpy, signal, sys
script, out = sys.argv[1], sys.argv[2]
mode = os.environ.get("FAKE_WRAP", "")
MARK = ".spindle-godot-import"
fired = []
if mode == "mkdir-fails":
    real_mkdir = os.mkdir
    def mkdir(path, *a, **k):
        if os.path.basename(path) == "project":
            raise PermissionError(13, "Permission denied (test)", path)
        return real_mkdir(path, *a, **k)
    os.mkdir = mkdir
elif mode == "signal-claim":
    real_mkdir = os.mkdir
    def mkdir(path, *a, **k):
        real_mkdir(path, *a, **k)
        if os.path.basename(path) == "src" and not fired:
            fired.append(1)
            os.kill(os.getpid(), signal.SIGTERM)
    os.mkdir = mkdir
elif mode == "new-taken":
    os.symlink(os.environ["FAKE_DECOY"], os.path.join(out, f"{MARK}.{os.getpid()}.new"))
elif mode == "vanish":
    seen = []
    def gone(real):
        def call(path, *a, **k):
            if os.path.basename(path) == "project":
                seen.append(1)
                if len(seen) > 1:
                    raise FileNotFoundError(2, "No such file or directory (test)", path)
            return real(path, *a, **k)
        return call
    os.lstat, os.stat = gone(os.lstat), gone(os.stat)
elif mode == "swap-mark":
    real_open = os.open
    def swap(path, flags, *a, **k):
        if os.path.basename(path) == MARK and not flags & (os.O_WRONLY | os.O_RDWR) and not fired:
            fired.append(1)
            mark = os.path.join(out, MARK)
            with open(mark) as f:
                text = f.read()
            with open(mark + ".copy", "w") as f:
                f.write(text)
            os.replace(mark + ".copy", mark)
        return real_open(path, flags, *a, **k)
    os.open = swap
elif mode == "other-uid":
    real_uid = os.getuid()
    os.getuid = lambda: real_uid + 1
elif mode == "sigbreak":
    signal.SIGBREAK = signal.SIGUSR1
elif mode == "prctl-fails":
    class NoPrctl:
        @staticmethod
        def prctl(*a):
            return -1
    ctypes.CDLL = lambda *a, **k: NoPrctl()
elif mode == "raise-at":
    line, n = os.environ["FAKE_AT_LINE"], int(os.environ["FAKE_AT_N"])
    runs = []
    def local(frame, event, arg):
        if event == "line" and linecache.getline(script, frame.f_lineno).strip() == line:
            runs.append(1)
            if len(runs) == n:
                sys.settrace(None)
                raise SystemExit(143)
        return local
    def tracer(frame, event, arg):
        if frame.f_code.co_filename == script and frame.f_code.co_name == "run":
            return local
        return None
    sys.settrace(tracer)
sys.argv = [script, out]
runpy.run_path(script, run_name="__main__")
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


def pgrp(pid):
    """The process group of a live process, from /proc; None when it is gone, a zombie or can't be read."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
    except (OSError, IndexError):
        return None
    return None if fields[0] == "Z" else int(fields[2])


def kill_group(pgid, pids):
    """SIGKILL the process group pgid, but only while one of pids (processes this test started or recorded) is still
    alive in it: a group whose id was reused by someone else is never signalled."""
    if any(pgrp(p) == pgid for p in pids):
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

    def start(self, wrap=None, preexec=None, **extra):
        with open(self.env["FAKE_RESULT"], "w") as f:
            json.dump(self.result, f)
        cmd = [sys.executable, SCRIPT, self.out]
        if wrap:
            cmd = [sys.executable, "-c", WRAP, SCRIPT, self.out]
            extra["FAKE_WRAP"] = wrap
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=dict(self.env, **extra),
                                start_new_session=True, cwd=self.tmp, preexec_fn=preexec or no_core)
        # After the test's own checks: anything the step left in the session this test started, so no sleeper
        # outlives the test.
        self.addCleanup(self.kill_leftovers, proc)
        return proc

    def kill_leftovers(self, proc):
        """The session this test started for proc, while the step (not yet reaped) or the Blender it recorded is
        still in it."""
        pids = [proc.pid] if proc.returncode is None else []
        pidfile = os.path.join(self.record, "blender.pid")
        if os.path.isfile(pidfile):
            with open(pidfile) as f:
                pids.append(int(f.read()))
        kill_group(proc.pid, pids)

    def finish(self, proc, timeout=120):
        try:
            data, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_group(proc.pid, [proc.pid])  # the session this test started; the step is still running
            data, _ = proc.communicate()
            self.fail(f"godot_import.py still ran after {timeout} s:\n{data.decode('utf-8', 'replace')[-3000:]}")
        return proc.returncode, data.decode("utf-8", "replace")

    def step(self, timeout=120, wrap=None, **extra):
        return self.finish(self.start(wrap, **extra), timeout)

    def keep_file(self, folder):
        """A file of the user's in folder, which no refused run may delete."""
        path = os.path.join(folder, "keep.txt")
        with open(path, "w") as f:
            f.write("someone else's")
        return path

    def mark(self):
        with open(os.path.join(self.out, MARK)) as f:
            return json.load(f)

    def write_mark(self, record):
        with open(os.path.join(self.out, MARK), "w") as f:
            json.dump(record, f)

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

    def test_a_folder_swapped_in_at_the_recorded_inode_is_refused_and_kept(self):
        # A user's folder that the file system happens to give the recorded device and inode: simulated by writing
        # its device and inode into the mark, so only the owner nonce tells the two apart.
        self.step()
        project = os.path.join(self.out, "project")
        shutil.rmtree(project)  # inside this test's own temporary folder
        os.makedirs(project)
        keep = self.keep_file(project)
        record = self.mark()
        st = os.lstat(project)
        record["made"]["project"][:2] = [st.st_dev, st.st_ino]
        self.write_mark(record)
        rc, text = self.step()
        self.assertEqual(rc, 2, text[-3000:])
        self.assertIn("did not make", text)
        self.assertTrue(os.path.isfile(keep), "the user's folder at the recorded inode was deleted")

    def test_an_owner_file_that_is_a_link_or_missing_is_refused(self):
        decoy = os.path.join(self.tmp, "decoy-owner")
        for case in ("missing", "link", "folder"):
            with self.subTest(case=case):
                self.step()
                project = os.path.join(self.out, "project")
                keep = self.keep_file(project)
                owner = os.path.join(project, ".spindle-owner")
                with open(owner) as f:
                    nonce = f.read()
                os.remove(owner)  # the owner file the step made in this test's temporary folder
                if case == "link":
                    with open(decoy, "w") as f:
                        f.write(nonce)
                    os.symlink(decoy, owner)
                elif case == "folder":
                    os.makedirs(owner)
                rc, text = self.step()
                self.assertEqual(rc, 2, text[-3000:])
                self.assertTrue(os.path.isfile(keep))
                shutil.rmtree(self.out)  # inside this test's own temporary folder
                os.makedirs(self.out)

    def test_a_mark_of_another_user_is_refused(self):
        self.step()
        keep = self.keep_file(os.path.join(self.out, "src"))
        rc, text = self.step(wrap="other-uid")
        self.assertEqual(rc, 2, text[-3000:])
        self.assertIn("belongs to another user", text)
        self.assertTrue(os.path.isfile(keep))

    def test_a_failure_after_clearing_names_what_was_cleared(self):
        self.step()
        rc, text = self.step(wrap="mkdir-fails")
        self.assertEqual(rc, 2, text[-3000:])
        self.assertNotIn("nothing was deleted", text, "it said nothing was deleted after clearing its folders")
        self.assertIn("already cleared src, project", text)
        self.assertIn("by hand", text)
        self.assertNotIn("Traceback", text)

    def test_a_signal_while_claiming_is_held_until_the_mark_is_written(self):
        self.step()
        rc, text = self.step(wrap="signal-claim")
        self.assertEqual(rc, 128 + signal.SIGTERM, text[-3000:])
        # The mark names the folders that are there now, so the next run takes them over instead of refusing.
        rc, text = self.step()
        self.assertNotEqual(rc, 2, f"a signal while claiming left folders the mark doesn't name:\n{text[-3000:]}")

    def test_the_new_mark_name_is_not_predictable(self):
        self.step()
        decoy = os.path.join(self.tmp, "decoy-new")
        with open(decoy, "w") as f:
            f.write("keep me")
        rc, text = self.step(wrap="new-taken", FAKE_DECOY=decoy)
        self.assertNotEqual(rc, 2, f"a file at the pid-named new mark blocked the run:\n{text[-3000:]}")
        with open(decoy) as f:
            self.assertEqual(f.read(), "keep me")

    def test_a_folder_vanishing_between_checks_exits_2_without_a_traceback(self):
        self.step()
        rc, text = self.step(wrap="vanish")
        self.assertEqual(rc, 2, text[-3000:])
        self.assertNotIn("Traceback", text)

    def test_a_mark_swapped_after_its_check_is_refused(self):
        self.step()
        keep = self.keep_file(os.path.join(self.out, "src"))
        rc, text = self.step(wrap="swap-mark")
        self.assertEqual(rc, 2, text[-3000:])
        self.assertIn("changed while it was read", text)
        self.assertTrue(os.path.isfile(keep))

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
        sent = time.monotonic()
        os.kill(proc.pid, signal.SIGTERM)
        rc, text = self.finish(proc, 60)
        waited = time.monotonic() - sent
        self.assertEqual(rc, 128 + signal.SIGTERM, text[-3000:])
        # The stop it interrupted runs on to its kill (about 7 s after the signal); an unheld signal exits at once.
        self.assertGreaterEqual(waited, 5, f"the step exited {waited:.1f} s after the signal, before its kill was due")
        self.assertTrue(gone_within([child], 5), "a signal during the stop left the stubborn Blender running")

    def test_an_exit_during_the_wait_still_stops_the_child(self):
        # SystemExit (or anything else) leaving the wait about 3 s in: the child must still be stopped by the step
        # (a TERM it records), not left to the kernel's kill when the step dies.
        proc = self.start("raise-at", FAKE_BLENDER="sleep", FAKE_AT_LINE="time.sleep(0.05)", FAKE_AT_N="60")
        child = self.blender_pid(proc)
        rc, text = self.finish(proc, 60)
        self.assertEqual(rc, 143, text[-3000:])
        self.assertTrue(gone_within([child], 10), "the child outlived the step")
        self.assertTrue(os.path.isfile(os.path.join(self.record, "blender.term")),
                        "the child was not stopped by the step (only killed when the step died)")

    def test_an_ignored_sigchld_from_the_caller_does_not_hide_a_failure(self):
        def ignore_sigchld():
            no_core()
            signal.signal(signal.SIGCHLD, signal.SIG_IGN)
        rc, text = self.finish(self.start(preexec=ignore_sigchld, FAKE_BLENDER="badbytes"))
        self.assertEqual(rc, 1, text[-3000:])
        self.assertIn("exited 1", text)

    def test_sigbreak_is_a_stop_signal_where_it_exists(self):
        proc = self.start("sigbreak", FAKE_BLENDER="sleep")
        child = self.blender_pid(proc)
        os.kill(proc.pid, signal.SIGUSR1)  # the wrapped step's SIGBREAK
        rc, text = self.finish(proc, 60)
        self.assertEqual(rc, 128 + signal.SIGUSR1, text[-3000:])
        self.assertIn("stopped by SIGUSR1", text)
        self.assertTrue(gone_within([child], 10))

    @unittest.skipUnless(sys.platform.startswith("linux"), "PR_SET_PDEATHSIG is Linux's")
    def test_a_failed_prctl_warns_and_goes_on(self):
        rc, text = self.step(wrap="prctl-fails")
        self.assertNotIn("Traceback", text)
        self.assertIn("core.glb:", text, f"the step stopped early:\n{text[-3000:]}")
        logs = os.path.join(self.out, "src", "logs")
        found = []
        for name in sorted(os.listdir(logs) if os.path.isdir(logs) else []):
            with open(os.path.join(logs, name), encoding="utf-8", errors="replace") as f:
                if "PR_SET_PDEATHSIG failed" in f.read():
                    found.append(name)
        self.assertTrue(found, "no child's log warns that PR_SET_PDEATHSIG failed")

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
    def test_a_log_that_is_a_link_is_never_written_through(self):
        decoy = os.path.join(self.tmp, "decoy-log")
        with open(decoy, "w") as f:
            f.write("keep me")
        for name in ("core", "timing", "kz3", "rc1", "godot-import", "godot-check"):
            os.symlink(decoy, os.path.join(self.out, f"{name}.log"))
        rc, text = self.step()
        self.assertNotIn("Traceback", text)
        with open(decoy) as f:
            self.assertEqual(f.read(), "keep me", "a log was written through a link")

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
