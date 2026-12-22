"""tests/run.py, the runner without Nix, agrees with nix/flake.nix: the same suites, commands and validator pin.
Also its validator download and refusals, offline; that each step gets a private home and XDG folders; and how it
stops a step: on a step timeout and on SIGTERM or SIGINT it stops the step and everything the step started, and
nothing else. Standard library only; no Blender needed."""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run  # noqa: E402

FLAKE = os.path.join(os.path.dirname(HERE), "nix", "flake.nix")


def flake():
    with open(FLAKE) as f:
        return f.read()


class Drift(unittest.TestCase):
    def test_validator_pin(self):
        text = flake()
        self.assertIn(f'url = "{run.VALIDATOR_URL}";', text)
        self.assertIn(f'hash = "{run.VALIDATOR_SRI}";', text)

    def test_suite_rule_and_command(self):
        text = flake()
        # The suite rule itself (prefix and suffix) is the inventory's, tests/suites.json: test_suites.py checks it.
        self.assertIn("lib.removeSuffix rule.suffix (lib.removePrefix rule.prefix file)", text)
        m = re.search(r"^\s*blender (.*) tests/\$\{file\} -- \$TMPDIR/out$", text, re.M)
        self.assertIsNotNone(m, "the flake's suite command changed")
        self.assertEqual(m.group(1).split(), run.BLENDER_ARGS)
        self.assertIn("-path '*/refusals' -prune", text, "the flake's glTF rule changed; update run.has_gltf")
        self.assertIn("node tests/gltf_validate.js ${gltfValidator} $TMPDIR/out", text)
        names = sorted(n for n in os.listdir(HERE) if n.startswith("blender_") and n.endswith(".py"))
        self.assertEqual(run.suite_files(), names)
        self.assertGreaterEqual(len(names), 3)

    def test_core_command(self):
        self.assertIn("python3 " + " ".join(run.CORE_CMD), flake())

    def test_tested_version_is_the_shell_pin(self):
        # The flake pins Blender through nixpkgs; the README names the tested version, and so does run.py.
        with open(os.path.join(os.path.dirname(HERE), "README.md")) as f:
            self.assertIn(f"tested on {run.TESTED_BLENDER}", f.read())

    def test_drift_is_caught(self):
        planted = flake().replace("--python-exit-code 1 -P tests/${file}", "--python-exit-code 0 -P tests/${file}")
        m = re.search(r"^\s*blender (.*) tests/\$\{file\} -- \$TMPDIR/out$", planted, re.M)
        self.assertNotEqual(m.group(1).split(), run.BLENDER_ARGS)


class Validator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="spindle-run-")
        self.saved = os.environ.pop("SPINDLE_GLTF_VALIDATOR", None)
        self.pin = run.VALIDATOR_SRI

    def tearDown(self):
        run.VALIDATOR_SRI = self.pin
        if self.saved is not None:
            os.environ["SPINDLE_GLTF_VALIDATOR"] = self.saved
        shutil.rmtree(self.tmp)

    def package(self, members):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            for name, data in members:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
        data = buf.getvalue()
        run.VALIDATOR_SRI = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
        return data

    def test_download_checked_unpacked_and_cached(self):
        data = self.package([("package/index.js", b"module.exports = {};\n"), ("package/package.json", b"{}")])
        calls = []

        def opener(url):
            calls.append(url)
            return io.BytesIO(data)

        got = run.validator_dir(self.tmp, opener)
        self.assertTrue(os.path.isfile(os.path.join(got, "index.js")))
        self.assertEqual(run.validator_dir(self.tmp, opener), got)
        self.assertEqual(calls, [run.VALIDATOR_URL])

    def test_wrong_hash_and_unsafe_entries_refused(self):
        data = self.package([("package/index.js", b"x")])
        with self.assertRaisesRegex(run.Missing, "not used"):
            run.validator_dir(self.tmp, lambda u: io.BytesIO(data + b"!"))
        evil = self.package([("package/../../escape.js", b"x")])
        with self.assertRaisesRegex(run.Missing, "unsafe"):
            run.validator_dir(self.tmp, lambda u: io.BytesIO(evil))
        self.assertEqual(os.listdir(self.tmp), [])

    def test_environment_override(self):
        os.environ["SPINDLE_GLTF_VALIDATOR"] = "/somewhere/else"
        self.assertEqual(run.validator_dir(self.tmp, lambda u: 1 / 0), "/somewhere/else")
        del os.environ["SPINDLE_GLTF_VALIDATOR"]

    def test_gltf_rule(self):
        os.makedirs(os.path.join(self.tmp, "a", "refusals"))
        open(os.path.join(self.tmp, "a", "refusals", "bad.glb"), "w").close()
        self.assertFalse(run.has_gltf(self.tmp))
        open(os.path.join(self.tmp, "a", "ok.GLTF"), "w").close()
        self.assertTrue(run.has_gltf(self.tmp))

    def test_sri(self):
        self.assertEqual(run.sri_hex("sha512-" + base64.b64encode(b"\x01\xff").decode()), ("sha512", "01ff"))


class Usage(unittest.TestCase):
    def test_unknown_suite_and_core_only(self):
        with open(os.devnull, "w") as null:
            saved = sys.stderr
            sys.stderr = null
            try:
                self.assertEqual(run.main(["no-such-suite"]), 2)
            finally:
                sys.stderr = saved

    def test_missing_blender(self):
        saved = os.environ.pop("SPINDLE_BLENDER", None)
        try:
            with self.assertRaisesRegex(run.Missing, "not an executable"):
                run.find_blender("/nonexistent/blender")
        finally:
            if saved is not None:
                os.environ["SPINDLE_BLENDER"] = saved


# A step that starts a child of its own, records both PIDs, and sleeps: what a Blender or Godot step looks like.
# FAKE_MODE=stubborn: the step ignores SIGTERM; leave: it exits at once, leaving its child running.
FAKE_STEP = r"""
import os, signal, subprocess, sys, time
mode = os.environ.get("FAKE_MODE", "")
if mode == "fail":
    sys.exit(3)
if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
grand = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
with open(os.environ["FAKE_PIDS"] + ".tmp", "w") as f:
    f.write(f"{os.getpid()} {grand.pid}")
os.replace(os.environ["FAKE_PIDS"] + ".tmp", os.environ["FAKE_PIDS"])
if mode != "leave":
    time.sleep(30)
"""

# run.main with the inventory cut down to that one step (as the core step, so no Blender and no validator).
# $FAKE_GRACE shortens the stop's grace where run.py reads STOP_GRACE at stop time. $FAKE_STOP_AT=N: a stop signal
# arrives just before the N-th time the runner holds signals (1: the start; 2: the timeout's stop or the check for
# leftovers), the way the signal handler raises it. $FAKE_NO_PRCTL: prctl returns -1.
DRIVER = r"""
import contextlib, os, signal, sys
sys.path.insert(0, %r)
import run, suites
run.CORE_CMD = [%r]
run.suites.steps = lambda tests=None: [suites.Step("fake", "unit", [], [])]
if os.environ.get("FAKE_GRACE"):
    run.STOP_GRACE = float(os.environ["FAKE_GRACE"])
if os.environ.get("FAKE_STOP_AT"):
    real_held, holds = run._held, []

    @contextlib.contextmanager
    def held():
        holds.append(1)
        if len(holds) == int(os.environ["FAKE_STOP_AT"]):
            run._Signals.pending, run._Signals.raised = signal.SIGTERM, True
            raise run.Stopped(signal.SIGTERM)
        with real_held():
            yield
    run._held = held
if os.environ.get("FAKE_NO_PRCTL"):
    import ctypes

    class NoPrctl:
        @staticmethod
        def prctl(*a):
            return -1
    ctypes.CDLL = lambda *a, **k: NoPrctl()
sys.exit(run.main(sys.argv[1:]))
"""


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


@unittest.skipIf(os.name == "nt", "process groups and POSIX signals; run.py's Windows branch has its own tests")
class Stop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="spindle-run-stop-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.step = os.path.join(self.tmp, "step.py")
        with open(self.step, "w") as f:
            f.write(FAKE_STEP)
        self.pids = os.path.join(self.tmp, "pids")
        self.out = os.path.join(self.tmp, "out")

    def start(self, *args, preexec=None, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_")}
        env.update(extra, FAKE_PIDS=self.pids)
        proc = subprocess.Popen([sys.executable, "-c", DRIVER % (HERE, self.step), "--out", self.out] + list(args),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, start_new_session=True,
                                cwd=self.tmp, preexec_fn=preexec or no_core)
        # The runner's own session, started here, while the runner is not yet reaped.
        self.addCleanup(lambda: kill_group(proc.pid, [proc.pid] if proc.returncode is None else []))
        return proc

    def finish(self, proc, timeout=60):
        try:
            data, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_group(proc.pid, [proc.pid])  # the session this test started; the runner is still running
            data, _ = proc.communicate()
            self.fail(f"run.py still ran after {timeout} s:\n{data.decode('utf-8', 'replace')[-3000:]}")
        return proc.returncode, data.decode("utf-8", "replace")

    def step_pids(self, proc=None):
        end = time.monotonic() + 60
        while not os.path.isfile(self.pids) and time.monotonic() < end and (proc is None or proc.poll() is None):
            time.sleep(0.05)
        self.assertTrue(os.path.isfile(self.pids), "the step never started")
        with open(self.pids) as f:
            pids = [int(x) for x in f.read().split()]
        # The step's own session (its leader's PID is the group's id): stopped after the test while the leader or
        # its child is still in it, whatever happened.
        self.addCleanup(kill_group, pids[0], pids)
        return pids

    def assertGone(self, pids, seconds=15):
        end = time.monotonic() + seconds
        while any(alive(p) for p in pids) and time.monotonic() < end:
            time.sleep(0.1)
        self.assertEqual([p for p in pids if alive(p)], [], "the step or its child is still running")

    def test_a_step_timeout_stops_the_step_and_what_it_started(self):
        rc, text = self.finish(self.start("--timeout", "2"))
        self.assertEqual(rc, 1, text)
        self.assertIn("timed out after 2 s", text)
        self.assertGone(self.step_pids())

    def test_stop_signals_stop_the_step_group_only_and_exit_non_zero(self):
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT):
            with self.subTest(signal=sig.name):
                if os.path.exists(self.pids):
                    os.remove(self.pids)
                bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                             start_new_session=True)
                try:
                    proc = self.start()
                    pids = self.step_pids(proc)
                    os.kill(proc.pid, sig)
                    rc, text = self.finish(proc)
                    self.assertEqual(rc, 128 + sig, text)
                    self.assertIn(f"stopped by {sig.name}", text)
                    self.assertGone(pids)
                    self.assertTrue(alive(bystander.pid), "a process outside the step's group was stopped too")
                finally:
                    bystander.kill()  # by its own PID: the process this test started
                    bystander.wait()

    def test_a_signal_during_a_timeout_stop_is_held_until_the_kill(self):
        proc = self.start("--timeout", "1", FAKE_MODE="stubborn", FAKE_GRACE="4")
        pids = self.step_pids(proc)
        time.sleep(3)  # the timeout (1 s) has sent TERM, which the step ignores; the KILL is due at 5 s (10 s before)
        os.kill(proc.pid, signal.SIGTERM)
        rc, text = self.finish(proc)
        self.assertEqual(rc, 128 + signal.SIGTERM, text)
        # The child ignores TERM too (it inherited that): only the group's KILL, which the held stop still sends,
        # ends it. Unheld, the runner exits mid-stop and the kernel kills the leader alone (PR_SET_PDEATHSIG).
        self.assertGone(pids, 5)

    def test_a_signal_at_a_handoff_still_stops_the_step(self):
        # A stop signal after the wait ended and before the stop or the leftover check took charge of the step.
        for case, args, extra in (("after a timeout", ("--timeout", "1"), {}),
                                  ("after the leader exited", (), {"FAKE_MODE": "leave"})):
            with self.subTest(case=case):
                if os.path.exists(self.pids):
                    os.remove(self.pids)  # this test's own record of the previous case
                proc = self.start(*args, FAKE_STOP_AT="2", **extra)
                pids = self.step_pids(proc)
                rc, text = self.finish(proc)
                self.assertEqual(rc, 128 + signal.SIGTERM, text)
                self.assertGone(pids, 10)

    def test_an_ignored_sigchld_from_the_caller_does_not_hide_a_failure(self):
        def ignore_sigchld():
            no_core()
            signal.signal(signal.SIGCHLD, signal.SIG_IGN)
        rc, text = self.finish(self.start(preexec=ignore_sigchld, FAKE_MODE="fail"))
        self.assertEqual(rc, 1, text)
        self.assertIn("FAIL fake", text)

    def test_a_step_log_that_is_a_link_is_refused(self):
        decoy = os.path.join(self.tmp, "decoy-log")
        with open(decoy, "w") as f:
            f.write("keep me")
        os.makedirs(self.out)
        os.symlink(decoy, os.path.join(self.out, "fake.log"))
        rc, text = self.finish(self.start(FAKE_MODE="fail"))
        self.assertEqual(rc, 2, text)
        self.assertIn("fake.log", text)
        with open(decoy) as f:
            self.assertEqual(f.read(), "keep me", "the step's log was written through a link")

    @unittest.skipUnless(sys.platform.startswith("linux"), "PR_SET_PDEATHSIG is Linux's")
    def test_a_failed_prctl_warns_and_the_step_goes_on(self):
        rc, text = self.finish(self.start(FAKE_MODE="leave", FAKE_NO_PRCTL="1"))
        self.assertEqual(rc, 0, text)
        self.assertGone(self.step_pids())
        with open(os.path.join(self.out, "fake.log"), encoding="utf-8", errors="replace") as f:
            self.assertIn("PR_SET_PDEATHSIG failed", f.read())

    @unittest.skipUnless(sys.platform.startswith("linux"), "PR_SET_PDEATHSIG is Linux's")
    def test_a_killed_runner_takes_its_step_leader_down(self):
        proc = self.start()
        pids = self.step_pids(proc)
        os.kill(proc.pid, signal.SIGKILL)  # the runner this test started
        proc.communicate()
        self.assertGone(pids[:1], 10)

    def test_what_a_step_leaves_running_is_stopped_and_named(self):
        rc, text = self.finish(self.start(FAKE_MODE="leave"))
        self.assertEqual(rc, 0, text)
        self.assertIn("left running", text)
        self.assertGone(self.step_pids())


# A step that records the home, XDG, Python and Blender variables it was given (FAKE_ENV), and stands in for Blender
# too: `--version` prints a version and records into FAKE_ENV.version.
RECORDED = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "PYTHONUSERBASE")
BLENDER_VARS = ("BLENDER_USER_CONFIG", "BLENDER_USER_SCRIPTS", "BLENDER_USER_RESOURCES", "BLENDER_USER_EXTENSIONS",
                "BLENDER_USER_DATAFILES")
RECORD_STEP = r"""
import json, os, sys
path = os.environ["FAKE_ENV"] + (".version" if "--version" in sys.argv else "")
with open(path, "w") as f:
    json.dump({k: os.environ.get(k) for k in %r}, f)
if "--version" in sys.argv:
    print("Blender 5.2.2")
"""

# run.main with the inventory cut down to one step of the kind $FAKE_KIND (unit, script or blender); node is never
# run (the step exports no glTF).
RECORD_DRIVER = r"""
import os, sys
sys.path.insert(0, %r)
import run, suites
which = run.shutil.which
run.shutil.which = lambda name, *a, **k: sys.executable if name == "node" else which(name, *a, **k)
step = os.path.relpath(%r, os.path.join(run.ROOT, "tests"))
kind = os.environ["FAKE_KIND"]
if kind == "unit":
    run.CORE_CMD = [%r]
needs = ["blender"] if kind == "blender" else []
run.suites.steps = lambda tests=None: [suites.Step("record", kind, [], needs, None if kind == "unit" else step)]
sys.exit(run.main(sys.argv[1:]))
"""


GLB_STEP = r"""
import os, sys
open(os.path.join(sys.argv[-1], "x.glb"), "wb").close()
"""


@unittest.skipIf(os.name == "nt", "the step's path is reached through tests/..; POSIX paths")
class ValidatorLog(unittest.TestCase):
    def test_a_validator_log_that_is_a_link_is_refused(self):
        tmp = tempfile.mkdtemp(prefix="spindle-run-vlog-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        step, out, decoy = (os.path.join(tmp, n) for n in ("step.py", "out", "decoy-log"))
        with open(step, "w") as f:
            f.write(GLB_STEP)
        with open(decoy, "w") as f:
            f.write("keep me")
        os.makedirs(out)
        os.symlink(decoy, os.path.join(out, "record.gltf-validator.log"))
        env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_")}
        env.update(FAKE_KIND="script", SPINDLE_GLTF_VALIDATOR=tmp)
        res = subprocess.run([sys.executable, "-c", RECORD_DRIVER % (HERE, step, step), "--out", out], env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("record.gltf-validator.log", res.stdout + res.stderr)
        with open(decoy) as f:
            self.assertEqual(f.read(), "keep me", "the validator's log was written through a link")


@unittest.skipIf(os.name == "nt", "the step's path is reached through tests/..; POSIX paths")
class PrivateHome(unittest.TestCase):
    def test_every_step_and_the_version_check_get_a_private_home(self):
        for kind in ("unit", "script", "blender"):
            with self.subTest(kind=kind):
                tmp = tempfile.mkdtemp(prefix="spindle-run-home-")
                self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
                step, record, out = (os.path.join(tmp, n) for n in ("step.py", "env.json", "out"))
                with open(step, "w") as f:
                    f.write(f"#!{sys.executable}\n" + RECORD_STEP % (RECORDED + BLENDER_VARS,))
                os.chmod(step, 0o755)
                decoy = {k: os.path.join(tmp, "decoy", k.lower()) for k in RECORDED + BLENDER_VARS}
                for d in decoy.values():
                    os.makedirs(d)
                env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_")}
                env.update(decoy, FAKE_ENV=record, FAKE_KIND=kind, SPINDLE_GLTF_VALIDATOR=tmp)
                args = ["--out", out] + (["--blender", step] if kind == "blender" else [])
                res = subprocess.run([sys.executable, "-c", RECORD_DRIVER % (HERE, step, step)] + args, env=env,
                                     capture_output=True, text=True, timeout=120)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                for path in [record] + ([record + ".version"] if kind == "blender" else []):
                    with open(path) as f:
                        got = json.load(f)
                    # The step's private home is under OUT; the version check's is a throwaway folder of its own.
                    base = os.path.realpath(out if path == record else tempfile.gettempdir())
                    for key in RECORDED:
                        value = os.path.realpath(got[key] or "/")
                        inside = os.path.commonpath([value, base]) == base and (
                            path == record or "spindle-blender-version-" in value)
                        self.assertTrue(inside, f"{os.path.basename(path)}: ran with {key}={got[key]}, not in "
                                                f"{'OUT' if path == record else 'its own folder'}")
                        self.assertNotIn(os.path.realpath(os.path.join(tmp, "decoy")), value)
                    for key in BLENDER_VARS:
                        self.assertIsNone(got[key], f"{os.path.basename(path)}: ran with {key}={got[key]}")


class Signals(unittest.TestCase):
    def test_sigbreak_is_a_stop_signal_where_it_exists(self):
        code = ("import signal, sys; sys.path.insert(0, %r); signal.SIGBREAK = signal.SIGUSR1; import run; "
                "print(signal.SIGUSR1 in run.STOP_SIGNALS)" % HERE)
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(res.stdout.strip(), "True", res.stderr)

    def test_a_reaped_step_is_never_signalled(self):
        class Reaped:
            pid = 2 ** 31 - 1  # not a process; killpg is a stand-in here anyway
            returncode = 0

            def wait(self, timeout=None):
                return 0

        with mock.patch.object(run, "WINDOWS", False), mock.patch.object(run.os, "killpg") as killpg:
            run.stop_step(Reaped(), grace=0)
        killpg.assert_not_called()


class StartThread(unittest.TestCase):
    def test_steps_start_from_the_main_thread_only(self):
        caught = []

        def worker():
            try:
                proc = run.start_step([sys.executable, "-c", "pass"], HERE, dict(os.environ), subprocess.DEVNULL)
                proc.wait()
                caught.append(None)
            except RuntimeError as error:
                caught.append(error)

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(60)
        self.assertIsInstance(caught[0], RuntimeError)


class FakeWindowsStep:
    """A stand-in for a Windows step's Popen: alive until taskkill or kill ends it; CTRL_BREAK fails (no console)."""
    pid = 4321
    returncode = None

    def __init__(self, calls):
        self.calls, self.alive = calls, True

    def poll(self):
        return None if self.alive else 1

    def send_signal(self, sig):
        self.calls.append("break")
        raise OSError("no console")

    def wait(self, timeout=None):
        self.calls.append("wait")
        if self.alive and timeout is not None:
            raise subprocess.TimeoutExpired("step", timeout)
        return 1

    def kill(self):
        self.calls.append("kill")
        self.alive = False


class WindowsStop(unittest.TestCase):
    """run.py's Windows stop, with stand-ins (it is not tested on Windows itself)."""

    def setUp(self):
        self.assertTrue(hasattr(run, "WINDOWS"), "run.py has no WINDOWS switch to test its Windows branch with")
        patcher = mock.patch.object(run, "WINDOWS", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_taskkill_runs_first_while_the_leader_is_alive(self):
        calls = []
        proc = FakeWindowsStep(calls)

        def taskkill(cmd, **kw):
            calls.append(cmd)
            proc.alive = False

        with mock.patch.object(run.subprocess, "run", taskkill):
            run.stop_step(proc, grace=0)
        self.assertEqual(calls[0], ["taskkill", "/T", "/F", "/PID", "4321"])
        self.assertNotIn("kill", calls)

    def test_without_taskkill_or_a_console_the_leader_is_killed(self):
        calls = []
        proc = FakeWindowsStep(calls)

        def no_taskkill(cmd, **kw):
            raise OSError("taskkill not found")

        with mock.patch.object(run.subprocess, "run", no_taskkill):
            run.stop_step(proc, grace=0)
        self.assertEqual(calls, ["break", "wait", "kill", "wait"])


if __name__ == "__main__":
    unittest.main()
