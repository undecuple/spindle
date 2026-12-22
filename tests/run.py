#!/usr/bin/env python3
"""Run Spindle's tests without Nix: the same checks as `nix flake check ./nix` (standard library only).

    python3 tests/run.py [--blender PATH] [--out DIR] [--timeout SECONDS] [--strict-version] [--no-kz3-cli] [--list]
                         [SUITE ...]

The steps come from the test inventory (tests/suites.py, which reads tests/suites.json), as the flake's checks do,
in this order (--list prints their names):
1. core: the pure-Python tests (python3 -m unittest discover -s tests), as the flake's `core` check.
2. Each headless Blender suite tests/blender_<name>.py, as the flake's check <name>: blender -b --factory-startup
   --python-exit-code 1 -P tests/blender_<name>.py -- OUT/<name>.
3. Each script suites.json lists, as the flake's check of the same name: kz3-cli runs tests/kz3_cli.sh OUT/kz3-cli
   (Linux and macOS; it needs bash), and godot-import runs tests/godot_import.py OUT/godot-import (it needs Godot 4:
   $SPINDLE_GODOT or godot on PATH).
Every step runs with a private home, OUT/<name>.home: HOME, the XDG config, data, cache and state folders and
PYTHONUSERBASE (on Windows also USERPROFILE, APPDATA and LOCALAPPDATA), without any BLENDER_USER_* variable, so
Blender, Godot and Python never read or write your own settings; so does the Blender version check, in a throwaway
folder. A step whose needs are missing here (bash, Godot, network, game files) is skipped with the reason. When a
Blender suite or a script exported glTF (outside any "refusals" folder), every file must pass the Khronos glTF
validator.

Blender comes from --blender, then $SPINDLE_BLENDER, then PATH. Spindle supports Blender 4.2 and later and is tested
on 5.2.2 LTS (the Nix pin): an older Blender is refused; another 4.2+ version runs with a warning, or is refused
with --strict-version.

The validator is the npm package the flake pins (gltf-validator 2.0.0-dev.3.10, Apache-2.0, test-only, never
shipped). $SPINDLE_GLTF_VALIDATOR (set by the Nix shell) names an unpacked copy; otherwise the package is downloaded
once into the user's cache folder ($XDG_CACHE_HOME/spindle, ~/Library/Caches/spindle or %LOCALAPPDATA%\\spindle)
and its SHA-512 checked against the pin before it is unpacked. It runs with the system's Node.js.

Each step's log is OUT/<name>.log (its validator's OUT/<name>.gltf-validator.log), opened with O_NOFOLLOW: a log
path that is a link or not a regular file is refused (exit 2) and never written through.

Each step runs in a process group of its own (a new session; on Windows a new process group), started from the main
thread. A step that runs longer than --timeout seconds (default 3600; 0 for none) is stopped and fails. Stopping a
step means its group, by the group's own id: SIGTERM, up to 10 seconds for the group to empty, then SIGKILL; nothing
outside the group is ever signalled, and a step already reaped is never signalled again. When a step's leader exits,
anything it left running in its group is stopped the same way and named in the step's line (its PID stays reserved
until then: the leader is reaped last). On SIGTERM, SIGINT (Ctrl+C), SIGHUP or SIGQUIT (SIGBREAK where there is one)
the runner stops the running step, keeps the outputs and exits 128 + the signal; a signal that arrives while a step
is being started or stopped is held until that is done, and one that arrives between those (after the wait, before a
stop took charge) still stops the step on the way out. The runner sets SIGCHLD to its default while it runs (an
ignored SIGCHLD, inherited from its caller, would hide the steps' exit codes) and restores it after. On Linux a step's
leader also gets SIGKILL from the kernel if the runner dies without stopping it (even by SIGKILL; PR_SET_PDEATHSIG,
which reaches the leader only: what the leader started is not reached that way); if prctl fails, the step's log
says so and the step runs without that guard. Other systems have no such guard. Elsewhere than Linux (macOS) the
group's members can't be listed, so the leader's exit stands for the group's: leftovers are not counted, and what a
leader left running gets SIGTERM and then SIGKILL at once, with no grace. On Windows (untested there) a stop is
`taskkill /T /F` on the step's PID while the leader is alive, else a CTRL_BREAK_EVENT and a kill of the leader, a
leader that exited is not followed further, and a log is checked for a link before it is opened (no O_NOFOLLOW).

tests/run.sh runs this inside the Nix shell. Naming suites (roundtrip, tools, rc, ..., core, kz3-cli) runs only
those. Prints PASS, FAIL or SKIP per step and one verdict line. Exit codes: 0 all passed, 1 a step failed or timed
out (its log is named), 2 bad usage or a missing tool, 128 + N stopped by signal N.
"""
import argparse
import base64
import contextlib
import hashlib
import io
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import suites  # noqa: E402  the test inventory, shared with nix/flake.nix

# The same pins and commands as nix/flake.nix; test_run.py fails when they differ.
VALIDATOR_URL = "https://registry.npmjs.org/gltf-validator/-/gltf-validator-2.0.0-dev.3.10.tgz"
VALIDATOR_SRI = "sha512-odJ4k0tRkGXiDGn78yDBg+fBbAIvBnXxh3RwAta0emSxGtyagFE8B4xELB1oYe3S5RD8Ci3uZAsZaascH2LAEQ=="
CORE_CMD = ["-W", "error::ResourceWarning", "-m", "unittest", "discover", "-s", "tests"]
BLENDER_ARGS = ["-b", "--factory-startup", "--python-exit-code", "1", "-P"]
TESTED_BLENDER = "5.2.2"
MIN_BLENDER = (4, 2)
STEP_TIMEOUT = 3600  # seconds per step, --timeout
STOP_GRACE = 10  # seconds between asking a stopped step to end and killing it


class Missing(Exception):
    pass


WINDOWS = os.name == "nt"
# The signals that stop the runner (and with it the running step): those this platform has.
STOP_SIGNALS = tuple(getattr(signal, n) for n in ("SIGTERM", "SIGINT", "SIGHUP", "SIGQUIT", "SIGBREAK")
                     if hasattr(signal, n))
# Variables that point Blender at the user's own folders; a step's private environment drops them.
BLENDER_USER_VARS = ("BLENDER_USER_CONFIG", "BLENDER_USER_SCRIPTS", "BLENDER_USER_RESOURCES",
                     "BLENDER_USER_EXTENSIONS", "BLENDER_USER_DATAFILES")
NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
NONBLOCK = getattr(os, "O_NONBLOCK", 0)


class Refused(Exception):
    """Something the runner won't write to or through (a log that is a link); main exits 2."""


class Stopped(Exception):
    """A stop signal (SIGTERM, SIGINT, SIGHUP, SIGQUIT; SIGBREAK on Windows) arrived."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


class _Signals:
    """The runner's signal state. A stop signal raises Stopped at once, except while a step is being started or
    stopped: then it is held (a flag, not a blocked signal mask, which the step would inherit) and raised when that
    is done, so a start is never left half-tracked and a stop always gets to its KILL. `live` is the running step
    that no stop has taken charge of yet: main stops it when Stopped reaches it."""
    pending = None
    raised = False
    depth = 0
    live = None


def _on_signal(signum, frame):
    if _Signals.pending is None:
        _Signals.pending = signum
    if _Signals.depth == 0 and not _Signals.raised:
        _Signals.raised = True
        raise Stopped(_Signals.pending)


@contextlib.contextmanager
def _held():
    """Hold stop signals for the block; raise Stopped after it when one arrived meanwhile."""
    _Signals.depth += 1
    try:
        yield
    finally:
        _Signals.depth -= 1
    if _Signals.depth == 0 and _Signals.pending is not None and not _Signals.raised:
        _Signals.raised = True
        raise Stopped(_Signals.pending)


def suite_files(tests=HERE):
    """tests/blender_<name>.py, sorted: the inventory's rule, which the flake reads too."""
    return suites.blender_files(tests)


def step_names(tests=HERE):
    """Every step this runner knows, in run order: the inventory's."""
    return suites.names(tests)


def find_blender(given=None):
    for cand in (given, os.environ.get("SPINDLE_BLENDER"), shutil.which("blender")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return os.path.abspath(cand)
        if cand and given and cand == given:
            raise Missing(f"--blender {given}: not an executable file")
    raise Missing("Blender not found: pass --blender PATH or set SPINDLE_BLENDER (Blender 4.2+, tested 5.2.2 from "
                  "blender.org)")


def blender_version(blender):
    """Blender's version, asked with a throwaway private home (its own temporary folder)."""
    with tempfile.TemporaryDirectory(prefix="spindle-blender-version-") as home:
        out = subprocess.run([blender, "-b", "--factory-startup", "--version"], capture_output=True, text=True,
                             env=private_env(os.environ, home), timeout=300).stdout
    m = re.search(r"^Blender (\d+)\.(\d+)\.(\d+)", out, re.M)
    if not m:
        raise Missing(f"{blender} --version printed no Blender version")
    return tuple(int(x) for x in m.groups())


def sri_hex(sri):
    algo, b64 = sri.split("-", 1)
    return algo, base64.b64decode(b64).hex()


def cache_dir():
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Caches")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "spindle")


def validator_dir(cache=None, opener=None):
    """The unpacked validator package: $SPINDLE_GLTF_VALIDATOR, or a hash-checked download in the cache."""
    given = os.environ.get("SPINDLE_GLTF_VALIDATOR")
    if given:
        return given
    algo, want = sri_hex(VALIDATOR_SRI)
    name = VALIDATOR_URL.rsplit("/", 1)[1][:-len(".tgz")]
    dest = os.path.join(cache or cache_dir(), name)
    stamp = os.path.join(dest, ".spindle-pin")
    if os.path.isfile(stamp):
        with open(stamp) as f:
            if f.read().strip() == want:
                return dest
    opener = opener or (lambda url: urllib.request.urlopen(url, timeout=120))
    with opener(VALIDATOR_URL) as r:
        data = r.read()
    got = hashlib.new(algo, data).hexdigest()
    if got != want:
        raise Missing(f"the glTF validator download's {algo} is {got[:16]}..., the pin is {want[:16]}...; not used")
    new = dest + ".new"
    if os.path.isdir(new):
        shutil.rmtree(new)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        members = []
        for m in t.getmembers():
            parts = m.name.split("/")
            if m.name.startswith("/") or ".." in parts or not (m.isfile() or m.isdir()):
                raise Missing(f"unsafe entry in the validator package: {m.name}")
            if len(parts) > 1:  # npm packs everything under package/; strip it, as the flake does
                m.name = "/".join(parts[1:])
                members.append(m)
        os.makedirs(new)
        t.extractall(new, members=members, filter="data")
    with open(os.path.join(new, ".spindle-pin"), "w") as f:
        f.write(want + "\n")
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    os.replace(new, dest)
    return dest


def has_gltf(folder):
    """True when folder holds a .glb or .gltf outside any refusals folder (the flake's find ... -prune rule)."""
    for d, dirs, files in os.walk(folder):
        dirs[:] = [x for x in dirs if x != "refusals"]
        if any(n.lower().endswith((".glb", ".gltf")) for n in files):
            return True
    return False


def private_env(base, home):
    """base with a home and settings folders of the step's own under home (made here): HOME, the XDG config, data,
    cache and state folders and PYTHONUSERBASE (on Windows also USERPROFILE, APPDATA and LOCALAPPDATA), and without
    the BLENDER_USER_* variables, so Blender, Godot and Python never read or write the user's own settings."""
    env = {k: v for k, v in base.items() if k.upper() not in BLENDER_USER_VARS}
    env["HOME"] = home
    folders = {"XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data", "XDG_CACHE_HOME": "cache",
               "XDG_STATE_HOME": "state", "PYTHONUSERBASE": "python"}
    if WINDOWS:
        env["USERPROFILE"] = home
        folders.update(APPDATA=os.path.join("AppData", "Roaming"), LOCALAPPDATA=os.path.join("AppData", "Local"))
    for key, sub in folders.items():
        env[key] = os.path.join(home, sub)
        os.makedirs(env[key], exist_ok=True)
    return env


def _die_with_runner():
    """Linux: a preexec function that has the kernel SIGKILL the step when the runner dies, even by SIGKILL
    (PR_SET_PDEATHSIG). The signal follows the thread that started the step, so steps start from the main thread
    only. It reaches the step's leader only; what the leader started is in the step's group and is stopped with it
    whenever the runner can still act. If prctl fails, a warning goes to the step's log and the step runs on. None
    elsewhere, or when prctl can't be found."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import ctypes
        prctl = ctypes.CDLL(None, use_errno=True).prctl
    except (ImportError, OSError, AttributeError):
        return None
    runner = os.getpid()

    def preexec():
        if prctl(1, int(signal.SIGKILL), 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
            os.write(2, b"run: warning: PR_SET_PDEATHSIG failed; this step won't die with the runner\n")
        if os.getppid() != runner:  # the runner died before that took effect
            os._exit(125)
    return preexec


def start_step(cmd, cwd, env, stdout):
    """Start a step in a process group of its own, so that stopping it stops everything it started, and only that."""
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("run.py starts steps from the main thread only (PR_SET_PDEATHSIG follows the thread)")
    if WINDOWS:
        return subprocess.Popen(cmd, cwd=cwd, env=env, stdout=stdout, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    return subprocess.Popen(cmd, cwd=cwd, env=env, stdout=stdout, stderr=subprocess.STDOUT, start_new_session=True,
                            preexec_fn=_die_with_runner())


def group_members(pgid):
    """The live processes in process group pgid, from /proc (Linux); None where /proc can't be read."""
    try:
        names = os.listdir("/proc")
    except OSError:
        return None
    found = []
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as f:
                fields = f.read().rsplit(b")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if len(fields) > 2 and fields[0] != b"Z" and int(fields[2]) == pgid:
            found.append(int(name))
    return found


def _leader_exited(proc):
    """True once the step's leader has exited. On POSIX it stays unreaped (waitid with WNOWAIT), so its PID, the
    group's id, cannot be reused until the group has been stopped and the leader is reaped."""
    if proc.returncode is not None:
        return True
    if WINDOWS or not hasattr(os, "waitid"):
        return proc.poll() is not None
    try:
        return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None
    except ChildProcessError:
        return True


def _wait_leader(proc, timeout):
    """Wait for the step's leader to exit, without reaping it (see _leader_exited); TimeoutExpired past timeout."""
    if WINDOWS or not hasattr(os, "waitid"):
        proc.wait(timeout=timeout or None)
        return
    end = time.monotonic() + timeout if timeout else None
    while not _leader_exited(proc):
        if end is not None and time.monotonic() >= end:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        time.sleep(0.05)


def _stop_windows(proc, grace):
    """Windows (untested there): `taskkill /T /F` on the step's own PID while its leader is still alive, so the whole
    tree is found; if taskkill can't run, a CTRL_BREAK_EVENT to the step's group (ignored without a console); then
    the leader is killed after grace seconds. What the leader started and left behind after it exited is not found."""
    if proc.poll() is None:
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            try:
                proc.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
            except OSError:
                pass
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def stop_step(proc, grace=None):
    """Stop a step's process group by the group's own id (its leader's PID): TERM, up to grace seconds (STOP_GRACE)
    for the group to empty, then KILL; then reap the leader. Signals nothing outside that group. Where /proc can't
    be read, the leader's exit stands for the group's. A step already reaped is left alone: its group id may belong
    to someone else by now. Call it with signals held (_held)."""
    if proc.returncode is not None:
        return
    grace = STOP_GRACE if grace is None else grace
    if WINDOWS:
        _stop_windows(proc, grace)
        return

    def group(sig):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass

    group(signal.SIGTERM)
    end = time.monotonic() + grace
    while time.monotonic() < end:
        live = group_members(proc.pid)
        if live == [] or (live is None and _leader_exited(proc)):
            break
        time.sleep(0.1)
    group(signal.SIGKILL)
    proc.wait()


def open_log(log):
    """A step's log for writing: O_WRONLY|O_CREAT|O_TRUNC|O_NOFOLLOW (on Windows, which has no O_NOFOLLOW, after a
    check that it is no link). A link or anything but a regular file is refused (Refused), never written through."""
    if not NOFOLLOW and os.path.islink(log):
        raise Refused(f"the log {log} is a link; nothing was written through it")
    try:
        fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | NOFOLLOW | NONBLOCK, 0o644)
    except OSError as error:
        raise Refused(f"can't write the log {log} ({error}); a link is never written through") from None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise Refused(f"the log {log} is not a regular file")
    return os.fdopen(fd, "w")


def run_step(name, cmd, log, env, cwd=ROOT, timeout=None):
    """Run one step into its log. Returns (exit code, seconds, note): the code is None when the step ran past
    timeout and was stopped; the note says what was stopped. After the leader exits, anything it left running in
    its group is stopped too. A stop signal (Stopped) stops the step's group before it propagates; until a stop has
    taken charge, the step is _Signals.live, so main stops it if Stopped comes from between those points."""
    t0 = time.monotonic()
    note = ""
    with open_log(log) as f:
        proc = None
        try:
            with _held():
                proc = start_step(cmd, cwd, env, f)
                _Signals.live = proc
            _wait_leader(proc, timeout)
        except subprocess.TimeoutExpired:
            with _held():
                _Signals.live = None  # this stop is in charge of the step now
                stop_step(proc)
            f.write(f"\nrun: {name} ran past {timeout:g} s and was stopped\n")
            return None, time.monotonic() - t0, f"timed out after {timeout:g} s"
        except BaseException:
            if proc is not None:
                with _held():
                    _Signals.live = None
                    stop_step(proc)
            raise
        with _held():
            _Signals.live = None
            left = [] if WINDOWS else group_members(proc.pid)
            if left is None or left:
                stop_step(proc)
            if left:
                note = f"stopped {len(left)} process(es) it left running"
                f.write(f"\nrun: {name} exited and left {len(left)} process(es) running; they were stopped\n")
            rc = proc.wait()
    return rc, time.monotonic() - t0, note


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("suites", nargs="*", help="core, kz3-cli or a suite name (default: all)")
    ap.add_argument("--blender", help="the Blender executable")
    ap.add_argument("--out", help="keep every output and log here (default: a temporary folder, kept on failure)")
    ap.add_argument("--timeout", type=float, default=STEP_TIMEOUT, metavar="SECONDS",
                    help=f"stop and fail a step that runs longer (default {STEP_TIMEOUT}; 0 for no limit)")
    ap.add_argument("--strict-version", action="store_true", help="refuse a Blender other than the tested version")
    ap.add_argument("--no-kz3-cli", action="store_true", help="skip tests/kz3_cli.sh")
    ap.add_argument("--list", action="store_true", help="print the step names in run order and exit")
    args = ap.parse_args(argv)
    steps = {s.name: s for s in suites.steps()}
    names = list(steps)
    if args.list:
        print("\n".join(names))
        return 0
    unknown = [s for s in args.suites if s not in names]
    if unknown:
        print(f"run: no such suite: {', '.join(unknown)}; suites: {' '.join(names)}", file=sys.stderr)
        return 2
    chosen = args.suites or [n for n in names if not (n == "kz3-cli" and args.no_kz3_cli)]
    if threading.current_thread() is not threading.main_thread():
        print("run: run.py runs from the main thread only", file=sys.stderr)
        return 2
    _Signals.pending, _Signals.raised, _Signals.depth, _Signals.live = None, False, 0, None
    saved = {sig: signal.signal(sig, _on_signal) for sig in STOP_SIGNALS}
    if hasattr(signal, "SIGCHLD"):  # an ignored SIGCHLD, inherited from the caller, would hide the steps' exit codes
        saved[signal.SIGCHLD] = signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    try:
        return run_steps(args, steps, chosen)
    except Refused as error:
        print(f"run: {error}", file=sys.stderr)
        return 2
    except Stopped as stopped:
        proc, _Signals.live = _Signals.live, None
        if proc is not None and proc.returncode is None:  # Stopped came before a stop took charge of the step
            with _held():
                stop_step(proc)
        name = signal.Signals(stopped.signum).name
        print(f"run: stopped by {name}; the running step and what it started were stopped; outputs kept",
              file=sys.stderr)
        return 128 + stopped.signum
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)


def run_steps(args, steps, chosen):
    needs_blender = any("blender" in steps[n].needs for n in chosen)
    needs_validator = any(steps[n].kind != "unit" for n in chosen)
    try:
        blender = None
        if needs_blender:
            blender = find_blender(args.blender)
            ver = blender_version(blender)
            text = ".".join(map(str, ver))
            if ver[:2] < MIN_BLENDER:
                raise Missing(f"Blender {text} is older than 4.2, which Spindle needs")
            if text != TESTED_BLENDER:
                if args.strict_version:
                    raise Missing(f"Blender {text}, but --strict-version wants the tested {TESTED_BLENDER}")
                print(f"run: warning: Blender {text}; Spindle is tested on {TESTED_BLENDER}")
            print(f"run: Blender {text} at {blender}")
        node = shutil.which("node") if needs_validator else None
        if needs_validator and not node:
            raise Missing("Node.js not found (node on PATH): the glTF validator runs on it; install Node.js 18 or "
                          "newer from your system's packages or nodejs.org")
        validator = validator_dir() if needs_validator else None
    except (Missing, OSError, subprocess.SubprocessError, tarfile.TarError) as e:
        print(f"run: {e}", file=sys.stderr)
        return 2
    # The real path: the Godot step refuses an output folder reached through a link (macOS's /tmp and /var are).
    out = os.path.realpath(args.out if args.out else tempfile.mkdtemp(prefix="spindle-tests-"))
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ)
    if blender:
        env["PATH"] = os.path.dirname(blender) + os.pathsep + env.get("PATH", "")
    failed, skipped = [], []
    for name in chosen:
        note = ""
        step = steps[name]
        log = os.path.join(out, f"{name}.log")
        why = suites.missing(step, env)
        if why:
            print(f"SKIP {name:10} ({why})", flush=True)
            skipped.append(name)
            continue
        senv = private_env(env, os.path.join(out, f"{name}.home"))
        if step.kind == "unit":
            rc, secs, note = run_step(name, [sys.executable] + CORE_CMD, log, senv, timeout=args.timeout)
        else:
            folder = os.path.join(out, name)
            os.makedirs(folder, exist_ok=True)
            if step.kind == "blender":
                cmd = [blender] + BLENDER_ARGS + [f"tests/{step.file}", "--", folder]
            else:
                cmd = (["bash"] if step.file.endswith(".sh") else [sys.executable]) + [f"tests/{step.file}", folder]
            rc, secs, note = run_step(name, cmd, log, senv, timeout=args.timeout)
            if rc == 0 and has_gltf(folder):
                vlog = os.path.join(out, f"{name}.gltf-validator.log")
                vrc, vsecs, vnote = run_step(name, [node, "tests/gltf_validate.js", validator, folder], vlog, senv,
                                             timeout=args.timeout)
                secs += vsecs
                note = "; ".join(x for x in (note, vnote) if x)
                if vrc != 0:
                    rc, log = vrc, vlog
        why = "; ".join(x for x in (note, "" if rc == 0 else f"log: {log}") if x)
        print(f"{'PASS' if rc == 0 else 'FAIL'} {name:10} {secs:7.1f}s" + (f"  ({why})" if why else ""), flush=True)
        if rc != 0:
            failed.append(name)
    ran = len(chosen) - len(skipped)
    print(f"run: {'FAIL' if failed else 'PASS'} ({ran - len(failed)} of {ran} passed"
          + (f", {len(skipped)} skipped: {', '.join(skipped)}" if skipped else "")
          + (f"; failed: {', '.join(failed)}; outputs kept in {out}" if failed else "") + ")")
    if not failed and not args.out:
        shutil.rmtree(out, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
