"""One inventory of test steps (tests/suites.json, read by tests/suites.py): every tests/test*.py and
tests/blender_*.py is in it, every other file in tests/ is a listed script or support file, and each entry point
runs exactly the inventory: tests/run.py, tests/run.sh and the flake's checks. Standard library only; no Blender."""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import suites  # noqa: E402

FLAKE = os.path.join(ROOT, "nix", "flake.nix")


def base(pattern):
    return sorted(os.path.basename(p) for p in glob.glob(os.path.join(HERE, pattern)))


class Inventory(unittest.TestCase):
    def test_every_suite_file_is_in_the_inventory(self):
        steps = suites.steps()
        unit = next(s for s in steps if s.kind == "unit")
        blender = sorted(f for s in steps if s.kind == "blender" for f in s.files)
        self.assertEqual(blender, base("blender_*.py"))
        self.assertGreaterEqual(len(blender), 3)
        self.assertLessEqual(set(base("test_*.py")), set(unit.files))
        self.assertIn("test_suites.py", unit.files)

    def test_no_problems(self):
        self.assertEqual(suites.problems(), [])

    def test_names(self):
        names = suites.names()
        self.assertEqual(names[0], "core")
        self.assertIn("kz3-cli", names)
        self.assertIn("godot-import", names)
        self.assertEqual(len(names), len(set(names)))
        for f in base("blender_*.py"):
            self.assertIn(f[len("blender_"):-len(".py")], names)

    def test_godot_import_runs_everywhere(self):
        # The Godot import check is a step of run.py, run.sh and the flake alike: its needs are in the sandbox.
        step = next((s for s in suites.steps() if s.name == "godot-import"), None)
        self.assertIsNotNone(step, "no godot-import step in tests/suites.json")
        self.assertIn("godot", step.needs)
        self.assertIn("godot-import", suites.flake_names())


class EntryPoints(unittest.TestCase):
    def test_run_py_plan_is_the_inventory(self):
        import run
        self.assertEqual(run.step_names(), suites.names())

    def test_run_sh_lists_the_inventory(self):
        if not shutil.which("bash"):
            self.skipTest("needs bash")
        if os.environ.get("SPINDLE_SUITES_LISTING"):
            self.skipTest("already inside run.sh --list: a run.sh that ran the tests instead must not recurse")
        env = dict(os.environ, SPINDLE_SUITES_LISTING="1")
        out = subprocess.run(["bash", os.path.join(HERE, "run.sh"), "--list"], capture_output=True, text=True,
                             timeout=120, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split(), suites.names())

    def test_flake_reads_the_inventory(self):
        with open(FLAKE) as f:
            text = f.read()
        for use in ('inventory = builtins.fromJSON (builtins.readFile (root + "/tests/suites.json"));',
                    "rule = inventory.blender;",
                    "lib.hasPrefix rule.prefix name && lib.hasSuffix rule.suffix name",
                    "(lib.filter inSandbox inventory.scripts)",
                    "builtins.elem need inventory.sandbox",
                    "SPINDLE_FLAKE_CHECKS = builtins.toJSON (builtins.attrNames checks);",
                    "} // suites // scripts;"):
            self.assertTrue(use in text, f"the flake no longer has: {use}")
        self.assertFalse('"blender_"' in text, "the flake names suites itself instead of reading tests/suites.json")
        self.assertFalse("kz3_cli" in text or "godot_import" in text,
                         "the flake names a script itself instead of reading tests/suites.json")
        self.assertTrue("godot = pkgs.godot_4;" in text and "pkgs.nodejs godot ]" in text,
                        "the flake's scripts and dev shell have no pinned Godot")

    @unittest.skipUnless(os.environ.get("SPINDLE_FLAKE_CHECKS"), "runs inside the flake's core check, which sets "
                         "SPINDLE_FLAKE_CHECKS to the flake's own check names")
    def test_flake_checks_are_the_inventory(self):
        self.assertEqual(sorted(json.loads(os.environ["SPINDLE_FLAKE_CHECKS"])), sorted(suites.flake_names()))


class Controls(unittest.TestCase):
    """Planted faults in a copy of the inventory must be reported."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="spindle-suites-")
        for f in suites.listing():
            shutil.copy(os.path.join(HERE, f), self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def plant(self, name, text=""):
        with open(os.path.join(self.tmp, name), "w") as f:
            f.write(text)

    def edit(self, change):
        with open(os.path.join(self.tmp, "suites.json")) as f:
            inv = json.load(f)
        change(inv)
        with open(os.path.join(self.tmp, "suites.json"), "w") as f:
            json.dump(inv, f)

    def test_copy_is_clean(self):
        self.assertEqual(suites.problems(self.tmp), [])

    def test_new_blender_suite_is_picked_up(self):
        self.plant("blender_planted.py")
        self.assertIn("planted", suites.names(self.tmp))
        self.assertIn("planted", suites.flake_names(self.tmp))
        self.assertEqual(suites.problems(self.tmp), [])

    def test_broken_discovery_leaves_the_planted_suite_unrun(self):
        self.plant("blender_planted.py")
        self.edit(lambda inv: inv["blender"].update(prefix="blender-"))
        self.assertNotIn("planted", suites.names(self.tmp))
        self.assertTrue(any("blender_planted.py is not run" in p for p in suites.problems(self.tmp)))

    def test_unlisted_check_is_reported(self):
        self.plant("godot_import.sh", "#!/usr/bin/env bash\n")
        self.assertEqual(len(suites.problems(self.tmp)), 1)
        self.assertIn("godot_import.sh is not run", suites.problems(self.tmp)[0])

    def test_needs_skip_and_sandbox(self):
        self.plant("net_check.sh")
        self.edit(lambda inv: inv["scripts"].append({"name": "net-check", "file": "net_check.sh",
                                                     "needs": ["network"]}))
        self.assertEqual(suites.problems(self.tmp), [])
        self.assertIn("net-check", suites.names(self.tmp))
        self.assertNotIn("net-check", suites.flake_names(self.tmp))
        step = next(s for s in suites.steps(self.tmp) if s.name == "net-check")
        self.assertIn("network", suites.missing(step, env={}, which=lambda _: None))
        self.assertIsNone(suites.missing(step, env={"SPINDLE_TEST_NETWORK": "1"}, which=lambda _: None))

    def test_godot_step_needs_godot(self):
        step = next(s for s in suites.steps(self.tmp) if s.name == "godot-import")
        self.assertIn("Godot", suites.missing(step, env={}, which=lambda _: None))
        self.assertIsNone(suites.missing(step, env={"SPINDLE_GODOT": "/x/godot"}, which=lambda _: None))
        self.assertIn("godot-import", suites.flake_names(self.tmp))
        self.edit(lambda inv: inv["sandbox"].remove("godot"))
        self.assertNotIn("godot-import", suites.flake_names(self.tmp))

    def test_bad_entries_reported(self):
        self.edit(lambda inv: inv["scripts"].extend([
            {"name": "core", "file": "kz3_cli.sh", "needs": ["blender"]},
            {"name": "gone", "file": "gone.sh", "needs": ["telepathy"]}]))
        found = "\n".join(suites.problems(self.tmp))
        self.assertIn("step name core is used twice", found)
        self.assertIn("unknown need telepathy", found)
        self.assertIn("tests/gone.sh is listed", found)


class Docs(unittest.TestCase):
    def test_code_map_names_the_inventory(self):
        with open(os.path.join(ROOT, "docs", "code-map.md")) as f:
            text = f.read()
        self.assertTrue(re.search(r"suites\.json", text))


if __name__ == "__main__":
    unittest.main()
