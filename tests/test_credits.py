"""CREDITS.md agrees with the files' own headers (docs/project.md, "Outside code and references").

Spindle's own files carry no copyright header, so any file with one is outside code and must be listed in CREDITS.md
with an allowed licence; a GPL-3.0-only file must say so. Run with the other unit tests."""
import os
import re
import shutil
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LICENCES = ("MIT", "GPL-3.0-or-later", "GPL-3.0-only")
SKIP_DIRS = {".git", "__pycache__", "local", "out"}
SKIP_FILES = {"LICENSE", "CREDITS.md"}
HEADER_LINES = 40
# A real header: the word followed by (c), the sign or a year, or an SPDX tag with an id. Built from fragments,
# so neither this comment nor the pattern's own text looks like a header.
HEADER = re.compile("Copy" + r"right\s+(\(c\)|\u00a9|\d{4})" + "|" + "SPDX-License-" + r"Identifier:\s*[A-Za-z0-9]", re.I)
ONLY = re.compile(r"GPL-3\.0-only|version 3 only|either version 3 of the License\b(?!, or)", re.I)
LISTED = re.compile(r"^\s*-\s+`([^`]+)`\s*:\s*(.*)$")
TEXT_EXT = {".py", ".md", ".toml", ".json", ".txt", ".sh", ".nix", ".svg", ".cfg", ".ini", ".yml", ".yaml"}


def headed_files(root):
    """Relative paths of text files whose first lines carry a copyright or SPDX header."""
    found = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            rel = os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
            if rel in SKIP_FILES or os.path.splitext(name)[1].lower() not in TEXT_EXT:
                continue
            with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as stream:
                head = [next(stream, "") for _ in range(HEADER_LINES)]
            if any(HEADER.search(line) for line in head):
                found.append((rel, "".join(head)))
    return found


def listed_files(credits_text):
    """{path: rest of line} for every ported-file line in CREDITS.md (example lines in backticks are skipped)."""
    out = {}
    for line in credits_text.splitlines():
        match = LISTED.match(line)
        if match and not match.group(1).startswith("`"):
            out[match.group(1)] = match.group(2)
    return out


def check(root):
    """Return a list of problems; empty when CREDITS.md and the headers agree."""
    path = os.path.join(root, "CREDITS.md")
    if not os.path.isfile(path):
        return ["CREDITS.md is missing"]
    with open(path, encoding="utf-8") as stream:
        listed = listed_files(stream.read())
    problems = []
    headed = dict(headed_files(root))
    for rel, head in headed.items():
        if rel not in listed:
            problems.append(f"{rel}: has a copyright or SPDX header but is not listed in CREDITS.md")
        elif ONLY.search(head) and "GPL-3.0-only" not in listed[rel]:
            problems.append(f"{rel}: its header is GPL-3.0-only; mark its CREDITS.md line GPL-3.0-only")
    for rel, rest in listed.items():
        if not os.path.isfile(os.path.join(root, rel)):
            problems.append(f"{rel}: listed in CREDITS.md but missing")
        elif rel not in headed:
            problems.append(f"{rel}: listed in CREDITS.md but has lost its original header")
        if not any(re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", rest) for name in LICENCES):
            problems.append(f"{rel}: CREDITS.md line names none of {', '.join(LICENCES)}")
    return problems


class Credits(unittest.TestCase):
    def test_repository_agrees(self):
        self.assertEqual(check(ROOT), [])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="credits-test-")
        os.makedirs(os.path.join(self.tmp, "spindle"))
        self.write("CREDITS.md", "# Credits\n\n## Demo\n- **Ported files:**\n")
        self.write("spindle/own.py", '"""Spindle\'s own file: no header."""\n')

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def write(self, rel, text, mode="w"):
        with open(os.path.join(self.tmp, rel), mode, encoding="utf-8") as stream:
            stream.write(text)

    def test_clean_tree(self):
        self.assertEqual(check(self.tmp), [])

    def test_listed_mit_file_passes(self):
        self.write("spindle/ported.py", "# Copyright (c) 2026 Someone\n# SPDX-License-Identifier: MIT\n")
        self.write("CREDITS.md", "  - `spindle/ported.py`: MIT, from `io/mesh.py`\n", "a")
        self.assertEqual(check(self.tmp), [])

    def test_unlisted_header_fails(self):
        self.write("spindle/ported.py", "# Copyright (c) 2026 Someone\n")
        self.assertIn("not listed", " ".join(check(self.tmp)))

    def test_gpl3_only_must_be_marked(self):
        self.write("spindle/ported.py", "# SPDX-License-Identifier: GPL-3.0-only\n")
        self.write("CREDITS.md", "  - `spindle/ported.py`: GPL-3.0-or-later, from `a.py`\n", "a")
        self.assertIn("mark its CREDITS.md line GPL-3.0-only", " ".join(check(self.tmp)))
        self.write("CREDITS.md", "# Credits\n  - `spindle/ported.py`: GPL-3.0-only, from `a.py`\n")
        self.assertEqual(check(self.tmp), [])

    def test_gpl3_or_later_text_is_not_only(self):
        self.write("spindle/ported.py", "# Copyright 2026 X\n# either version 3 of the License, or\n"
                                       "# (at your option) any later version.\n")
        self.write("CREDITS.md", "  - `spindle/ported.py`: GPL-3.0-or-later, from `a.py`\n", "a")
        self.assertEqual(check(self.tmp), [])

    def test_missing_and_headerless_listed_files_fail(self):
        self.write("CREDITS.md", "  - `spindle/gone.py`: MIT, from `a.py`\n", "a")
        self.assertIn("missing", " ".join(check(self.tmp)))
        self.write("CREDITS.md", "# Credits\n  - `spindle/own.py`: MIT, from `a.py`\n")
        self.assertIn("lost its original header", " ".join(check(self.tmp)))

    def test_licence_must_be_allowed(self):
        self.write("spindle/ported.py", "# Copyright (c) 2026 Someone\n")
        for line in ("Apache-2.0, from `a.py`", "MIT-0, from `a.py`", "from `a.py`"):
            with self.subTest(line=line):
                self.write("CREDITS.md", f"# Credits\n  - `spindle/ported.py`: {line}\n")
                self.assertIn("names none of", " ".join(check(self.tmp)))

    def test_no_credits_file(self):
        os.remove(os.path.join(self.tmp, "CREDITS.md"))
        self.assertEqual(check(self.tmp), ["CREDITS.md is missing"])


if __name__ == "__main__":
    unittest.main()
