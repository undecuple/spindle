"""Spindle's test inventory: every test step, read from tests/suites.json and the files in tests/ (standard library
only). tests/run.py and tests/run.sh take their steps from here, and nix/flake.nix reads the same suites.json, so a
new suite is added in one place or, for the usual kinds, in none:

- core: every tests/test*.py, run together by `python3 -m unittest discover -s tests`;
- one step per headless Blender suite tests/blender_<name>.py, named <name>;
- the scripts suites.json lists by hand (tests/kz3_cli.sh as kz3-cli), each with what it needs.

Every other file in tests/ must be listed in suites.json as support (a fixture, a helper or a runner), so a check
that nothing runs cannot be added silently; test_suites.py fails until it is a step or support.

A step's needs say what it needs to run: blender, bash, godot, network or game-files. The runners skip a step with
the reason when a need is missing (Blender is found and checked by the runner first); the flake builds only the
steps whose needs are all in "sandbox".

    python3 tests/suites.py            # the steps, their kinds, files and needs
    python3 tests/suites.py --names    # step names only, one per line
    python3 tests/suites.py --flake    # the names nix flake check builds
"""
import fnmatch
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

NEEDS = {
    "blender": "Blender 4.2 or later (--blender, $SPINDLE_BLENDER or PATH)",
    "bash": "bash on PATH",
    "godot": "Godot 4 ($SPINDLE_GODOT or godot on PATH)",
    "network": "network access (set SPINDLE_TEST_NETWORK=1)",
    "game-files": "your own game files ($SPINDLE_GAME_FILES); never in the flake",
}


class Step:
    def __init__(self, name, kind, files, needs, command_file=None):
        self.name, self.kind, self.files, self.needs = name, kind, list(files), list(needs)
        self.file = command_file  # the file the step runs (blender and script steps)

    def __repr__(self):
        return f"Step({self.name!r}, {self.kind!r}, {self.files!r}, {self.needs!r})"


def load(tests=HERE):
    with open(os.path.join(tests, "suites.json"), encoding="utf-8") as f:
        return json.load(f)


def listing(tests=HERE):
    return sorted(n for n in os.listdir(tests) if os.path.isfile(os.path.join(tests, n)) and not n.startswith("."))


def unit_files(tests=HERE, inv=None):
    inv = inv or load(tests)
    return [n for n in listing(tests) if n.endswith(".py") and fnmatch.fnmatchcase(n, inv["unit"]["pattern"])]


def blender_files(tests=HERE, inv=None):
    """tests/blender_<name>.py, sorted: the same rule as nix/flake.nix (prefix and suffix from suites.json)."""
    rule = (inv or load(tests))["blender"]
    return [n for n in listing(tests) if n.startswith(rule["prefix"]) and n.endswith(rule["suffix"])]


def blender_name(file, inv=None):
    rule = (inv or load())["blender"]
    return file[len(rule["prefix"]):-len(rule["suffix"])]


def steps(tests=HERE):
    """Every step in run order: core, the Blender suites by name, then the listed scripts."""
    inv = load(tests)
    out = [Step(inv["unit"]["name"], "unit", unit_files(tests, inv), inv["unit"]["needs"])]
    for f in blender_files(tests, inv):
        out.append(Step(blender_name(f, inv), "blender", [f], inv["blender"]["needs"], f))
    for s in inv["scripts"]:
        out.append(Step(s["name"], "script", [s["file"]], s["needs"], s["file"]))
    return out


def names(tests=HERE):
    return [s.name for s in steps(tests)]


def flake_names(tests=HERE):
    """The steps nix flake check builds: those whose needs the build sandbox has."""
    sandbox = set(load(tests)["sandbox"])
    return [s.name for s in steps(tests) if set(s.needs) <= sandbox]


def missing(step, env=None, which=shutil.which):
    """Why a step cannot run here (a need that is missing), or None. Blender is the runner's to find and check."""
    env = os.environ if env is None else env
    have = {
        "blender": True,
        "bash": bool(which("bash")),
        "godot": bool(env.get("SPINDLE_GODOT") or which("godot")),
        "network": env.get("SPINDLE_TEST_NETWORK") == "1",
        "game-files": bool(env.get("SPINDLE_GAME_FILES")),
    }
    for need in step.needs:
        if not have.get(need, False):
            return f"needs {NEEDS.get(need, need)}"
    return None


def problems(tests=HERE):
    """What is wrong with the inventory: files in tests/ that no step runs and are not support, duplicate names,
    unknown needs, listed files that are gone. Empty when all is well."""
    inv = load(tests)
    found = []
    all_steps = steps(tests)
    seen = set()
    for s in all_steps:
        if s.name in seen:
            found.append(f"step name {s.name} is used twice")
        seen.add(s.name)
        for need in s.needs:
            if need not in NEEDS:
                found.append(f"step {s.name}: unknown need {need} (known: {', '.join(NEEDS)})")
    for need in inv["sandbox"]:
        if need not in NEEDS:
            found.append(f"sandbox: unknown need {need}")
    files = set(listing(tests))
    claimed = {f for s in all_steps for f in s.files} | set(inv["support"])
    for f in sorted(claimed - files):
        found.append(f"tests/{f} is listed in tests/suites.json but does not exist")
    for f in sorted(files - claimed):
        found.append(f"tests/{f} is not run by any step: name it test_*.py or blender_*.py, or list it in "
                     "tests/suites.json (scripts, or support for a helper)")
    return found


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args == ["--names"]:
        print("\n".join(names()))
    elif args == ["--flake"]:
        print("\n".join(flake_names()))
    elif not args:
        flake = set(flake_names())
        for s in steps():
            where = "" if s.name in flake else "  (not in the flake)"
            print(f"{s.name:12} {s.kind:8} needs: {', '.join(s.needs) or 'python'}{where}")
            print(f"{'':12} {' '.join(s.files) or '(none)'}")
    else:
        print("usage: python3 tests/suites.py [--names | --flake]", file=sys.stderr)
        return 2
    bad = problems()
    for p in bad:
        print(f"suites: {p}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
