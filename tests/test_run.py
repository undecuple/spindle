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
import time
import unittest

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
FAKE_STEP = r"""
import os, subprocess, sys, time
grand = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
with open(os.environ["FAKE_PIDS"] + ".tmp", "w") as f:
    f.write(f"{os.getpid()} {grand.pid}")
os.replace(os.environ["FAKE_PIDS"] + ".tmp", os.environ["FAKE_PIDS"])
time.sleep(30)
"""

# run.main with the inventory cut down to that one step (as the core step, so no Blender and no validator).
DRIVER = r"""
import sys
sys.path.insert(0, %r)
import run, suites
run.CORE_CMD = [%r]
run.suites.steps = lambda tests=None: [suites.Step("fake", "unit", [], [])]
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


@unittest.skipIf(os.name == "nt", "process groups and POSIX signals; run.py's Windows branch is documented there")
class Stop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="spindle-run-stop-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.step = os.path.join(self.tmp, "step.py")
        with open(self.step, "w") as f:
            f.write(FAKE_STEP)
        self.pids = os.path.join(self.tmp, "pids")

    def start(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_")}
        env["FAKE_PIDS"] = self.pids
        out = os.path.join(self.tmp, "out")
        return subprocess.Popen([sys.executable, "-c", DRIVER % (HERE, self.step), "--out", out] + list(args),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, start_new_session=True)

    def finish(self, proc, timeout=60):
        try:
            data, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)  # the group this test started; the leader is still running
            data, _ = proc.communicate()
            self.fail(f"run.py still ran after {timeout} s:\n{data.decode('utf-8', 'replace')[-3000:]}")
        return proc.returncode, data.decode("utf-8", "replace")

    def step_pids(self):
        with open(self.pids) as f:
            return [int(x) for x in f.read().split()]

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

    def test_sigterm_and_sigint_stop_the_step_group_and_exit_non_zero(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig.name):
                if os.path.exists(self.pids):
                    os.remove(self.pids)
                proc = self.start()
                end = time.monotonic() + 60
                while not os.path.isfile(self.pids) and proc.poll() is None and time.monotonic() < end:
                    time.sleep(0.05)
                self.assertTrue(os.path.isfile(self.pids), "the step never started")
                pids = self.step_pids()
                os.kill(proc.pid, sig)
                rc, text = self.finish(proc)
                self.assertEqual(rc, 128 + sig, text)
                self.assertIn(f"stopped by {sig.name}", text)
                self.assertGone(pids)


# A script step that records the home and XDG folders it was given.
RECORD_STEP = r"""
import json, os, sys
with open(os.environ["FAKE_ENV"], "w") as f:
    json.dump({k: os.environ.get(k) for k in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME")}, f)
"""

# run.main with the inventory cut down to that script step; node is never run (the step exports no glTF).
RECORD_DRIVER = r"""
import os, sys
sys.path.insert(0, %r)
import run, suites
which = run.shutil.which
run.shutil.which = lambda name, *a, **k: sys.executable if name == "node" else which(name, *a, **k)
step = os.path.relpath(%r, os.path.join(run.ROOT, "tests"))
run.suites.steps = lambda tests=None: [suites.Step("record", "script", [], [], step)]
sys.exit(run.main(sys.argv[1:]))
"""


@unittest.skipIf(os.name == "nt", "the step's path is reached through tests/..; POSIX paths")
class PrivateHome(unittest.TestCase):
    def test_a_step_gets_a_private_home_and_xdg_folders(self):
        tmp = tempfile.mkdtemp(prefix="spindle-run-home-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        step, record, out = (os.path.join(tmp, n) for n in ("step.py", "env.json", "out"))
        with open(step, "w") as f:
            f.write(RECORD_STEP)
        decoy = {k: os.path.join(tmp, "decoy", k.lower()) for k in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                                                                     "XDG_CACHE_HOME")}
        for d in decoy.values():
            os.makedirs(d)
        env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_")}
        env.update(decoy, FAKE_ENV=record, SPINDLE_GLTF_VALIDATOR=tmp)
        res = subprocess.run([sys.executable, "-c", RECORD_DRIVER % (HERE, step), "--out", out], env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        with open(record) as f:
            got = json.load(f)
        for key, value in got.items():
            self.assertTrue(value and os.path.commonpath([os.path.realpath(value), os.path.realpath(out)])
                            == os.path.realpath(out), f"the step ran with {key}={value}, outside {out}")


if __name__ == "__main__":
    unittest.main()
