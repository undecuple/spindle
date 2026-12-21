#!/usr/bin/env python3
"""Run Spindle's tests without Nix: the same checks as `nix flake check ./nix` (standard library only).

    python3 tests/run.py [--blender PATH] [--out DIR] [--strict-version] [--no-kz3-cli] [SUITE ...]

1. core: the pure-Python tests (python3 -m unittest discover -s tests), as the flake's `core` check.
2. Each headless Blender suite tests/blender_<name>.py, as the flake's check <name>: blender -b --factory-startup
   --python-exit-code 1 -P tests/blender_<name>.py -- OUT/<name>, with a private HOME. When the suite exported glTF
   (outside any "refusals" folder), every file must pass the Khronos glTF validator.
3. kz3-cli: tests/kz3_cli.sh, which tests/run.sh also runs (Linux and macOS; it needs bash).

Blender comes from --blender, then $SPINDLE_BLENDER, then PATH. Spindle supports Blender 4.2 and later and is tested
on 5.2.2 LTS (the Nix pin): an older Blender is refused; another 4.2+ version runs with a warning, or is refused
with --strict-version.

The validator is the npm package the flake pins (gltf-validator 2.0.0-dev.3.10, Apache-2.0, test-only, never
shipped). $SPINDLE_GLTF_VALIDATOR (set by the Nix shell) names an unpacked copy; otherwise the package is downloaded
once into the user's cache folder ($XDG_CACHE_HOME/spindle, ~/Library/Caches/spindle or %LOCALAPPDATA%\\spindle)
and its SHA-512 checked against the pin before it is unpacked. It runs with the system's Node.js.

Naming suites (roundtrip, tools, rc, ..., core, kz3-cli) runs only those. Prints PASS or FAIL per step and one
verdict line. Exit codes: 0 all passed, 1 a step failed (its log is named), 2 bad usage or a missing tool.
"""
import argparse
import base64
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# The same pins and commands as nix/flake.nix; test_run.py fails when they differ.
VALIDATOR_URL = "https://registry.npmjs.org/gltf-validator/-/gltf-validator-2.0.0-dev.3.10.tgz"
VALIDATOR_SRI = "sha512-odJ4k0tRkGXiDGn78yDBg+fBbAIvBnXxh3RwAta0emSxGtyagFE8B4xELB1oYe3S5RD8Ci3uZAsZaascH2LAEQ=="
CORE_CMD = ["-W", "error::ResourceWarning", "-m", "unittest", "discover", "-s", "tests"]
BLENDER_ARGS = ["-b", "--factory-startup", "--python-exit-code", "1", "-P"]
TESTED_BLENDER = "5.2.2"
MIN_BLENDER = (4, 2)


class Missing(Exception):
    pass


def suite_files(tests=HERE):
    """tests/blender_<name>.py, sorted: the flake's rule (prefix blender_, suffix .py)."""
    return sorted(n for n in os.listdir(tests) if n.startswith("blender_") and n.endswith(".py"))


def suite_name(file):
    return file[len("blender_"):-len(".py")]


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


def run_step(name, cmd, log, env, cwd=ROOT):
    t0 = time.monotonic()
    with open(log, "w") as f:
        rc = subprocess.run(cmd, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT).returncode
    return rc, time.monotonic() - t0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("suites", nargs="*", help="core, kz3-cli or a suite name (default: all)")
    ap.add_argument("--blender", help="the Blender executable")
    ap.add_argument("--out", help="keep every output and log here (default: a temporary folder, kept on failure)")
    ap.add_argument("--strict-version", action="store_true", help="refuse a Blender other than the tested version")
    ap.add_argument("--no-kz3-cli", action="store_true", help="skip tests/kz3_cli.sh")
    args = ap.parse_args(argv)
    names = ["core"] + [suite_name(f) for f in suite_files()] + ["kz3-cli"]
    unknown = [s for s in args.suites if s not in names]
    if unknown:
        print(f"run: no such suite: {', '.join(unknown)}; suites: {' '.join(names)}", file=sys.stderr)
        return 2
    chosen = args.suites or [n for n in names if not (n == "kz3-cli" and args.no_kz3_cli)]
    needs_blender = any(n != "core" for n in chosen)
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
        node = shutil.which("node") if needs_blender else None
        if needs_blender and not node:
            raise Missing("Node.js not found (node on PATH): the glTF validator runs on it; install Node.js 18 or "
                          "newer from your system's packages or nodejs.org")
        validator = validator_dir() if needs_blender else None
    except (Missing, OSError, subprocess.SubprocessError, tarfile.TarError) as e:
        print(f"run: {e}", file=sys.stderr)
        return 2
    out = os.path.abspath(args.out) if args.out else tempfile.mkdtemp(prefix="spindle-tests-")
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ)
    if blender:
        env["PATH"] = os.path.dirname(blender) + os.pathsep + env.get("PATH", "")
    failed = []
    for name in chosen:
        log = os.path.join(out, f"{name}.log")
        if name == "core":
            rc, secs = run_step(name, [sys.executable] + CORE_CMD, log, env)
        elif name == "kz3-cli":
            if not shutil.which("bash"):
                print("SKIP kz3-cli   (needs bash)")
                continue
            rc, secs = run_step(name, ["bash", "tests/kz3_cli.sh", os.path.join(out, "kz3")], log, env)
        else:
            folder = os.path.join(out, name)
            home = os.path.join(out, f"{name}.home")
            os.makedirs(folder, exist_ok=True)
            os.makedirs(home, exist_ok=True)
            senv = dict(env, HOME=home)
            rc, secs = run_step(name, [blender] + BLENDER_ARGS + [f"tests/blender_{name}.py", "--", folder], log, senv)
            if rc == 0 and has_gltf(folder):
                vlog = os.path.join(out, f"{name}.gltf-validator.log")
                vrc, vsecs = run_step(name, [node, "tests/gltf_validate.js", validator, folder], vlog, senv)
                secs += vsecs
                if vrc != 0:
                    rc, log = vrc, vlog
        print(f"{'PASS' if rc == 0 else 'FAIL'} {name:10} {secs:7.1f}s" + ("" if rc == 0 else f"  (log: {log})"),
              flush=True)
        if rc != 0:
            failed.append(name)
    print(f"run: {'FAIL' if failed else 'PASS'} ({len(chosen) - len(failed)} of {len(chosen)} passed"
          + (f"; failed: {', '.join(failed)}; outputs kept in {out}" if failed else "") + ")")
    if not failed and not args.out:
        shutil.rmtree(out, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
