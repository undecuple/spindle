# Changelog

All notable changes to Spindle are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Fixed
- Command line: a scene file that isn't readable JSON (not UTF-8, a number too long, nested too deep) and a scene with a
  list or an object where a face's vertex index or a track's bone name belongs are bad input, exit 2 in one line; they
  ended in a traceback and exit 1. A line break in a name no longer splits a scene's error message.
- Killzone 3 archives: a damaged compressed block is refused in one line, exit 2. Its raw bytes were taken as the data, so
  damage in a level's streamed meshes and textures was imported without a word.
- Killzone 3 archives: a size in a damaged header or block table is checked against the file before anything is read; it
  could ask for up to 4 GB of memory. A manifest that names more files than the archive has is refused in one line.
- Killzone 3 RTTI schema: a schema file of the wrong shape, one that lacks a member the level needs and one that gives a
  member a type the reader can't use are refused in one line that says what is wrong, exit 2; they ended in a traceback
  and exit 1. Only the classes and types a level uses are checked.
- Killzone 3: an empty texture folder (`--option textures=`) means none, as an empty option does for every reader. The
  textures were written into the current folder, also when that was the game's own.
- R&C Tools of Destruction: a Tie table whose rows are 0 bytes long is refused in one line, not with a
  ZeroDivisionError.

### Tests
- Every reader, the RTTI schema and scene files are read with damaged copies of the synthetic inputs, 300 of each from a
  fixed seed: each must give a scene or a refusal in one line. `SPINDLE_DAMAGE_SEED` and `SPINDLE_DAMAGE_COUNT` try
  others, or more.

## [0.1.1] - 2026-12-22

A bug-fix release. Three failures now end with the exit code and the one-line message the README
describes; everything else in this release is tests and documentation.

### Assets
- `spindle-0.1.1.zip`: the Blender add-on (Blender 4.2 or later; 5.2.2 LTS is the tested version). Install it with
  Edit > Preferences > Get Extensions > Install from Disk.
- `spindle-cli-0.1.1.tar.gz`: the headless toolkit (the `spindle/` package, docs and licence).
- `SHA256SUMS`: checksums of both files.

### After updating
- Install the new add-on zip over the old one (or replace the `spindle/` folder of the headless toolkit). Nothing
  else is needed.
- A script that tests the command line's exit code now sees 2 for a scene whose texture file is missing or is a
  folder (it was 1, or 0 for a folder), and 1 for an output that can't be written (it was 2).
- Batch runs key their conversion cache on Spindle's version, so the first batch run after updating converts every
  job again, once, and fills the cache anew.

### Fixed
- Command line: a scene that names a texture file that is missing, a folder, not a regular file or can't be read is
  bad input, exit 2 in one line naming the file and the material slots that use it, checked before the build, for
  `scene` and `read` alike. A missing or unreadable file exited with 1 and a traceback, and a folder built and
  exported without its image (exit 0). A texture that goes missing after that check, while the build loads it, is a
  build failure: exit 1 in one line.
- Command line: an output that can't be written (the colour sidecar or the `--record` file: a full disk, a folder
  that can't be written, a path taken by a folder) is an export failure, exit 1 in one line; it exited with 2 as if
  the arguments were bad. A `--record` file that can't be written after bad arguments no longer turns their exit 2
  into a traceback and exit 1.
- R&C archives: a damaged zlib or LZMA block in a PSARC archive is reported as malformed input (exit 2, no
  traceback), not as a codec error. ([#21])

### Tests
- Clip timing evidence: the timing suite adds clips at 25, 24 and 30000/1001 fps whose peak is an interior key off
  Godot's default 30 Hz import grid, and checks that each export keeps every source key at its exact time and value.
  Beside each exported GLB it writes test-only evidence (each clip's source rate and key times, bound to the GLB's
  SHA-256), and a three-stage check (digest, timestamps, peak) reads it. A flattened source peak, a key off its
  frame grid, keys out of order and a stale report are each refused by their own guard. It runs in the `timing`
  suite and, without Blender, in `core`.
- A two-joint skin check against an independent scalar reference: the exported glTF's joints, parent order, joint
  indices, weights and palette, each rest transform times its inverse bind matrix against the identity, and the
  vertex positions at a clip's bind, midpoint and endpoint keys; then the same in Godot's import, posed straight on
  its skeleton. Seven controls (a swapped palette, a transposed matrix, an invalid joint index, zero or halved
  weights, a wrongly bound second skeleton, a child joint before its parent) are each rejected by their own guard
  before any pose is evaluated. The tolerance (0.00001) is experimental. It is the `skin` suite and part of the
  `godot-import` step.
- A Godot 4.7 import check of the exported scenes: the core fixture, one-second clips at 15, 30 and 60 fps, and the
  synthetic Killzone 3 and R&C HD levels are imported into a headless Godot and checked for shared meshes, extras as
  metadata, skin binds and skeleton bones, clip lengths and the sidecar. It is the `godot-import` step in the suite
  inventory, and the flake runs it too. ([#22])
- The step runner and the Godot import step keep to their own folders and processes ([#23]):
  - The Godot import step deletes a reused folder only when its device, inode and a random owner nonce all match its
    mark, works through one descriptor of the output folder, and never writes a log through a link (its logs are
    now in `src/logs/`).
  - The Godot step waits for Blender and Godot with signals held and polls them, so a stop signal always stops the
    child and can't hang the stop; an ignored SIGCHLD no longer hides a failure.
  - `tests/run.py` stops a step's whole process group on SIGTERM, SIGINT, SIGHUP or SIGQUIT and on its timeout,
    stops what a step leaves running, refuses a step or validator log that is a link, never signals a reaped step,
    resets SIGCHLD while it runs, and warns when PR_SET_PDEATHSIG can't be set; on Linux a step's leader dies with
    the runner.
  - Every test step, and the Blender version check, runs with private home, XDG and Python folders;
    `BLENDER_USER_*` variables are dropped.

## [0.1.0] - 2026-12-21

First release. Spindle reads data from your own copy of a game through per-title readers, builds one neutral,
validated scene, opens it in Blender for editing, and exports glTF (GLB) that Godot 4 imports as is.

### Assets
- `spindle-0.1.0.zip`: the Blender add-on (Blender 4.2 or later; 5.2.2 LTS is the tested version). Install it with
  Edit > Preferences > Get Extensions > Install from Disk.
- `spindle-cli-0.1.0.tar.gz`: the headless toolkit (the `spindle/` package, docs and licence).
- `SHA256SUMS`: checksums of both files.

### Added
- Core: scene format and validation, reader registry, Blender build, Godot-ready glTF export, command line and
  add-on shell (import of scene files and game files with each reader's options, glTF export, preferences).
- Scene features: texture slots with wrap, alpha compare, blend and depth state; vertex-colour spaces, skin weights,
  per-instance colours; cameras, object and clip animation with per-clip timing; source-exact meshes.
- Tools: batch runs with a conversion cache, change reports between two conversion outputs, combining OBJ, GLB and
  glTF exports into one .blend, read-back checks.
- Readers: Ratchet & Clank levels, models, textures and materials (HD collection, Deadlocked HD and the later
  games); a Killzone 3 level reader (meshes, vertex streams, textures, materials) that is still in progress.

### Notes
- Every exported glTF in the tests passes the Khronos glTF validator. Only Linux is tested so far.
- Spindle never decrypts anything and holds no keys; you supply your own legally obtained game files.
- Licensed GPL-3.0-or-later.

[Unreleased]: https://github.com/undecuple/spindle/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/undecuple/spindle/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/undecuple/spindle/releases/tag/v0.1.0
[#21]: https://github.com/undecuple/spindle/pull/21
[#22]: https://github.com/undecuple/spindle/pull/22
[#23]: https://github.com/undecuple/spindle/pull/23
