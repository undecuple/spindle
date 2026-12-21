# Contributing to Spindle

Issues and pull requests are welcome: bug reports, reader fixes, new readers, core features and docs.

## Before you open an issue

- Say which game and version, which reader (`blender ... cli.py -- readers` lists them), the Blender version and the
  exact message.
- **Never attach game files,** extracted assets, captures of game data, keys or file hashes from your copy. Describe
  the file instead: its name, size and what the reader said about it.

## Pull requests

New to the code? [docs/code-map.md](docs/code-map.md) shows where everything is and how the parts connect.

- **Tests:** `nix develop ./nix -c tests/run.sh` must pass, and `nix flake check ./nix` too. CI runs the latter on
  every pull request ([.github/workflows/flake-check.yml](.github/workflows/flake-check.yml)); it reports and is not
  required for merging. Without Nix,
  `python3 tests/run.py --blender PATH` runs the same checks. New behaviour comes with
  a test on synthetic data that the test generates itself.
- **New test files:** all three read one inventory, `tests/suites.json`. Name a unit test `tests/test_<topic>.py`
  and a headless Blender suite `tests/blender_<name>.py` and every runner picks it up, with nothing else to edit. A
  check of another kind (a shell script, a Godot import) goes in the inventory's `scripts` with what it needs, and a
  new helper or fixture in its `support`; `tests/test_suites.py` fails until it is listed
  ([docs/code-map.md](docs/code-map.md#tests-tests)).
- **Readers:**
  - put them in `spindle/formats/<title>/`;
  - read only the file they're given, never write next to it, and hold no keys;
  - declare every option they read as an `Option` (required or not, choices, file or folder), so the CLI and the
    Blender import dialog can check and show it ([docs/core.md](docs/core.md#adding-a-reader-formatstitle));
  - document the format in `docs/`, marking guesses as assumptions;
  - extend the neutral scene in the core rather than work around it in one reader: an optional field with a
    default and a test ([docs/core.md](docs/core.md)).
- **No game data, ever:** no extracted assets, captures, keys, decryption code, or catalogues taken from game data
  (file lists, name or hash tables, offsets). Optional checks against your own copy stay local and opt-in.
- **Outside code:** a format reference is fine. Ported code keeps its original licence header and gets a line in
  [CREDITS.md](CREDITS.md). Sources must be MIT or GPL-3.0-or-later; GPL-3.0-only files stay GPL-3.0-only and are
  marked as such. Any other licence needs the maintainers first. Details: [docs/project.md](docs/project.md).
- Keep commits focused, with plain, descriptive messages.

## Privacy scan

CI scans the commits of every pull request ([.github/workflows/privacy-scan.yml](.github/workflows/privacy-scan.yml)):
- author and committer are identities listed in [.github/privacy_scan.json](.github/privacy_scan.json);
- no attribution trailer (such as `Co-Authored-By` or `Signed-off-by`) or "Generated with" line in a commit message or
  an added line;
- no private term in a commit message, an added line or the path of an added or renamed file;
- no secret, by gitleaks with [.gitleaks.toml](.gitleaks.toml).

The scan is open-net's `tools/privacy_scan.py`, run as an outside tool at a pinned commit with Spindle's settings;
none of its code is in this repository. To run it before pushing:

```sh
git clone https://github.com/undecuple/open-net ../open-net && git -C ../open-net checkout 066652d4c575b5b9d126292b4669bdc1fe03e55a
python3 ../open-net/tools/privacy_scan.py --repo . --config .github/privacy_scan.json --range origin/main..HEAD
```

The private terms are never in the repository. Put them, one per line, in `.privacy-terms` at the top of your
checkout (git-ignored), pass `--terms FILE`, or set `PRIVACY_TERMS`. A term matches as a case-insensitive substring;
a line starting with `re:` is a regular expression. Without a list the term check is skipped, with one line saying
so. A finding names only the place and the term's number, never the term or the matching text. CI's list is the
`PRIVACY_TERMS` repository secret, which is empty for pull requests from forks; there the other checks still run.

## Licence

By contributing you agree that your contribution is licensed under GPL-3.0-or-later, as Spindle is.
