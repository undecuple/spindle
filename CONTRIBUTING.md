# Contributing to Spindle

Issues and pull requests are welcome: bug reports, reader fixes, new readers, core features and docs.

## Before you open an issue

- Say which game and version, which reader (`blender ... cli.py -- readers` lists them), the Blender version and the
  exact message.
- **Never attach game files,** extracted assets, captures of game data, keys or file hashes from your copy. Describe
  the file instead: its name, size and what the reader said about it.

## Pull requests

New to the code? [docs/code-map.md](docs/code-map.md) shows where everything is and how the parts connect.

- **Tests:** `nix develop ./nix -c tests/run.sh` must pass, and `nix flake check ./nix` too. Without Nix,
  `python3 tests/run.py --blender PATH` runs the same checks. New behaviour comes with
  a test on synthetic data that the test generates itself.
- **Readers:**
  - put them in `spindle/formats/<title>/`;
  - read only the file they're given, never write next to it, and hold no keys;
  - document the format in `docs/`, marking guesses as assumptions;
  - extend the neutral scene in the core rather than work around it in one reader: an optional field with a
    default and a test ([docs/core.md](docs/core.md)).
- **No game data, ever:** no extracted assets, captures, keys, decryption code, or catalogues taken from game data
  (file lists, name or hash tables, offsets). Optional checks against your own copy stay local and opt-in.
- **Outside code:** a format reference is fine. Ported code keeps its original licence header and gets a line in
  [CREDITS.md](CREDITS.md). Sources must be MIT or GPL-3.0-or-later; GPL-3.0-only files stay GPL-3.0-only and are
  marked as such. Any other licence needs the maintainers first. Details: [docs/project.md](docs/project.md).
- Keep commits focused, with plain, descriptive messages.

## Licence

By contributing you agree that your contribution is licensed under GPL-3.0-or-later, as Spindle is.
