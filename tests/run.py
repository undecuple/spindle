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
Every step but core runs with a private home, OUT/<name>.home: HOME and the XDG config, data, cache and state
folders (on Windows APPDATA and LOCALAPPDATA too), so Blender and Godot never read or write your own settings.
A step whose needs are missing here (bash, Godot, network, game files) is skipped with the reason. When a Blender
suite or a script exported glTF (outside any "refusals" folder), every file must pass the Khronos glTF validator.

Blender comes from --blender, then $SPINDLE_BLENDER, then PATH. Spindle supports Blender 4.2 and later and is tested
on 5.2.2 LTS (the Nix pin): an older Blender is refused; another 4.2+ version runs with a warning, or is refused
with --strict-version.

The validator is the npm package the flake pins (gltf-validator 2.0.0-dev.3.10, Apache-2.0, test-only, never
shipped). $SPINDLE_GLTF_VALIDATOR (set by the Nix shell) names an unpacked copy; otherwise the package is downloaded
once into the user's cache folder ($XDG_CACHE_HOME/spindle, ~/Library/Caches/spindle or %LOCALAPPDATA%\\spindle)
and its SHA-512 checked against the pin before it is unpacked. It runs with the system's Node.js.

Each step runs in a process group of its own (a new session; on Windows a new process group). A step that runs
longer than --timeout seconds (default 3600; 0 for none) is stopped and fails. On SIGTERM or SIGINT (Ctrl+C) the
runner stops the running step and everything it started, by that group's own id: SIGTERM, up to 10 seconds, then
SIGKILL; it never stops anything else. It then exits 128 + the signal and keeps the outputs. On Windows the stop is a
CTRL_BREAK_EVENT to the step's group, then `taskkill /T /F` on the step's own process tree (untested there).

tests/run.sh runs this inside the Nix shell. Naming suites (roundtrip, tools, rc, ..., core, kz3-cli) runs only
those. Prints PASS, FAIL or SKIP per step and one verdict line. Exit codes: 0 all passed, 1 a step failed or timed
out (its log is named), 2 bad usage or a missing tool, 128 + N stopped by signal N.
"""
import argparse
import base64
import hashlib
import io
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


class Stopped(Exception):
    """SIGTERM or SIGINT arrived."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


_stopping = [False]


def _on_signal(signum, frame):
    if not _stopping[0]:  # later signals while a step is being stopped do not cut that short
        _stopping[0] = True
        raise Stopped(signum)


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
    out = subprocess.run([blender, "-b", "--factory-startup", "--version"], capture_output=True, text=True,
                         timeout=300).stdout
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


def private_home(home):
    """The variables that give a step a home and settings folders of its own, under home (made here)."""
    env = {"HOME": home}
    folders = {"XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data", "XDG_CACHE_HOME": "cache",
               "XDG_STATE_HOME": "state"}
    if os.name == "nt":
        folders.update(APPDATA=os.path.join("AppData", "Roaming"), LOCALAPPDATA=os.path.join("AppData", "Local"))
    for key, sub in folders.items():
        env[key] = os.path.join(home, sub)
        os.makedirs(env[key], exist_ok=True)
    return env


def start_step(cmd, cwd, env, stdout):
    """Start a step in a process group of its own, so that stopping it stops everything it started, and only that."""
    if os.name == "nt":
        return subprocess.Popen(cmd, cwd=cwd, env=env, stdout=stdout, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    return subprocess.Popen(cmd, cwd=cwd, env=env, stdout=stdout, stderr=subprocess.STDOUT, start_new_session=True)


def stop_step(proc, grace=STOP_GRACE):
    """Stop a step's process group, by the group's own id (the step's PID): TERM, up to grace seconds, then KILL."""
    if os.name == "nt":
        if proc.poll() is None:
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
            proc.wait()
        return

    def group(sig):
        try:
            os.killpg(proc.pid, sig)
            return True
        except ProcessLookupError:  # nothing left in the group
            return False

    group(signal.SIGTERM)
    end = time.monotonic() + grace
    while time.monotonic() < end:
        if proc.poll() is not None and not group(0):
            return
        time.sleep(0.1)
    group(signal.SIGKILL)
    proc.wait()


def run_step(name, cmd, log, env, cwd=ROOT, timeout=None):
    """Run one step into its log. Returns (exit code, seconds); the code is None when the step ran past timeout and
    was stopped. SIGTERM or SIGINT (Stopped) stops the step's group before it propagates."""
    t0 = time.monotonic()
    with open(log, "w") as f:
        proc = start_step(cmd, cwd, env, f)
        try:
            rc = proc.wait(timeout=timeout or None)
        except subprocess.TimeoutExpired:
            stop_step(proc)
            f.write(f"\nrun: {name} ran past {timeout:g} s and was stopped\n")
            rc = None
        except BaseException:
            stop_step(proc)
            raise
    return rc, time.monotonic() - t0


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
        return run_steps(args, steps, chosen)
    _stopping[0] = False
    saved = {sig: signal.signal(sig, _on_signal) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        return run_steps(args, steps, chosen)
    except Stopped as stopped:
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
    out = os.path.abspath(args.out) if args.out else tempfile.mkdtemp(prefix="spindle-tests-")
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ)
    if blender:
        env["PATH"] = os.path.dirname(blender) + os.pathsep + env.get("PATH", "")
    failed, skipped = [], []
    for name in chosen:
        step = steps[name]
        log = os.path.join(out, f"{name}.log")
        why = suites.missing(step, env)
        if why:
            print(f"SKIP {name:10} ({why})", flush=True)
            skipped.append(name)
            continue
        if step.kind == "unit":
            rc, secs = run_step(name, [sys.executable] + CORE_CMD, log, env, timeout=args.timeout)
        else:
            folder = os.path.join(out, name)
            os.makedirs(folder, exist_ok=True)
            senv = dict(env, **private_home(os.path.join(out, f"{name}.home")))
            if step.kind == "blender":
                cmd = [blender] + BLENDER_ARGS + [f"tests/{step.file}", "--", folder]
            else:
                cmd = (["bash"] if step.file.endswith(".sh") else [sys.executable]) + [f"tests/{step.file}", folder]
            rc, secs = run_step(name, cmd, log, senv, timeout=args.timeout)
            if rc == 0 and has_gltf(folder):
                vlog = os.path.join(out, f"{name}.gltf-validator.log")
                vrc, vsecs = run_step(name, [node, "tests/gltf_validate.js", validator, folder], vlog, senv,
                                      timeout=args.timeout)
                secs += vsecs
                if vrc != 0:
                    rc, log = vrc, vlog
        why = f"timed out after {args.timeout:g} s; log: {log}" if rc is None else f"log: {log}"
        print(f"{'PASS' if rc == 0 else 'FAIL'} {name:10} {secs:7.1f}s" + ("" if rc == 0 else f"  ({why})"),
              flush=True)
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
