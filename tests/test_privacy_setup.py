"""The privacy scan's setup (CONTRIBUTING.md#privacy-scan): the workflow runs a pinned scan with Spindle's settings,
the settings are well formed and catch an attribution trailer, and the term file is git-ignored. The scan itself is
an outside tool, tested where it lives."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "privacy-scan.yml"
CONFIG = ROOT / ".github" / "privacy_scan.json"
IDENTITY = re.compile(r"^[^<>]+ <[^<>@\s]+@[^<>\s]+>$")


class Workflow(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_the_scan_is_pinned_to_a_commit(self):
        m = re.search(r"repository: undecuple/open-net\n\s+ref: (\S+)", self.text)
        self.assertIsNotNone(m)
        self.assertRegex(m.group(1), r"^[0-9a-f]{40}$")
        # CONTRIBUTING.md's local run uses the same commit
        self.assertIn("checkout " + m.group(1), (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8"))

    def test_it_runs_with_spindles_settings_and_gitleaks_required(self):
        self.assertIn("--config .github/privacy_scan.json", self.text)
        self.assertIn("--gitleaks require", self.text)
        self.assertRegex(self.text, r"(?m)^  pull_request:\n    branches: \[main\]$")
        self.assertIn("PRIVACY_TERMS: ${{ secrets.PRIVACY_TERMS }}", self.text)
        for uses in re.findall(r"uses: (\S+)", self.text):
            self.assertRegex(uses, r"@[0-9a-f]{40}$", uses)


class Settings(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(CONFIG.read_text(encoding="utf-8"))

    def test_identities_and_patterns_are_well_formed(self):
        for role in ("authors", "committers"):
            self.assertTrue(self.data[role], role)
            for entry in self.data[role]:
                self.assertRegex(entry, IDENTITY)
        for item in self.data["attribution"]:
            re.compile(item["re"], re.IGNORECASE)
        self.assertEqual(self.data["trailer_exempt_authors"], [])

    def test_the_patterns_catch_a_trailer_and_pass_a_plain_message(self):
        pats = [re.compile(item["re"], re.IGNORECASE) for item in self.data["attribution"]]
        hits = lambda line: any(p.search(line) for p in pats)  # noqa: E731
        self.assertTrue(hits("Co-Authored" + "-By: Someone <someone@example.invalid>"))
        self.assertTrue(hits("Generated" + " with an example tool"))
        self.assertFalse(hits("Readers: a fix for the material table"))

    def test_the_term_file_is_ignored(self):
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".privacy-terms", lines)


if __name__ == "__main__":
    unittest.main()
