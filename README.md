<p align="center">
  <img src="docs/assets/banner.png" alt="Spindle: your own game data in, editable scenes and Godot-ready glTF out" width="100%">
</p>

<p align="center">
  <b>Read your own console game data. Edit it in Blender. Export it for Godot.</b><br>
  <sub>GPL-3.0-or-later · Blender 4.2+ (tested on 5.2.2 LTS) · glTF 2.0 tuned for Godot 4.7 · early development</sub>
</p>

---

Spindle is a Blender add-on and headless toolkit for the native Godot ports of console games. Per-title **readers**
turn data from your own copy of a game into one documented, neutral scene format. The game-agnostic **core** builds
that scene in Blender, where you can inspect and edit it. It then exports **glTF that Godot imports as is**: meshes,
materials, skeletons, skins, animations and instanced placement.

The same pipeline runs without a window. A port's local build calls it headless, on the player's machine, from the
player's own files.

Its sibling [Loom](https://github.com/undecuple/loom) builds the port itself: it checks the player's files,
recompiles the game's code ahead of time into a Godot extension and assembles the Godot project, importing
Spindle's glTF only after Godot loads it cleanly. Spindle spins the thread; Loom weaves the game.

## Highlights

- **One neutral scene format.** Readers emit plain data: meshes, materials, skeletons, animations and objects. A validator names the exact place of any problem. The core never sees a game format, and readers never touch Blender.
- **A Blender scene you can edit.** It builds into one collection:
  - Y-up sources are converted to Blender's Z-up, with unit scaling;
  - skinned meshes come with armatures and vertex groups;
  - each animation gets its own action on an NLA track;
  - materials are Principled BSDF, with textures, normal maps, alpha clip and double-sided faces;
  - custom properties keep each object's source details for write-back.
- **Instancing preserved.** Objects that share a mesh share one Blender mesh and one glTF mesh, so a level with thousands of repeated props stays small in Blender and in Godot.
- **glTF tuned for Godot 4.7.**
  - GLB, Y-up;
  - skins kept as skins;
  - one glTF animation per action;
  - custom properties exported as extras, which Godot keeps as node metadata;
  - no tangents, which Godot generates on import.
  The same call works across Blender 4.2 to 5.x.
- **Headless by design.** `readers`, `scene` and `read` commands for local builds and CI, with clear exit codes.
- **Pinned and tested.** A Nix shell pins Blender. Every test uses synthetic data, so the suite runs anywhere, including in CI and inside the Nix build sandbox.

## How it works

```mermaid
flowchart LR
    A["Your own game files"] --> B["Title reader<br/><code>spindle/formats/&lt;title&gt;/</code>"]
    B --> C["Neutral scene<br/>(validated)"]
    C --> D["Blender scene<br/>inspect · edit"]
    D --> E["glTF 2.0 (.glb)<br/>tuned for Godot"]
    E --> F["Godot port's local build<br/>(Loom)"]
```

## Platforms

| Console | Core | Readers |
|---|---|---|
| PlayStation 3 | ready | Ratchet & Clank (HD collection, Deadlocked HD and the later games); Killzone 3 in progress. See [docs/games.md](docs/games.md) |
| PlayStation 2 | the same core applies | planned |
| PlayStation | the same core applies | planned |

The core is console-neutral: supporting a new console means adding readers, not changing the pipeline.

## Requirements

- Blender 4.2 or later, on Windows, macOS or Linux. Blender 5.2.2 LTS is the tested version: the pinned Nix shell
  provides it, and so does [blender.org](https://download.blender.org/release/Blender5.2/).
- Your own legally obtained copy of each game, already in a form the title's reader accepts. Spindle never decrypts anything and holds no keys.
- Optionally, Nix with flakes, for the pinned toolchain: `nix develop ./nix`. Nothing needs Nix: the tests run
  with any Blender 4.2+, Python 3 and Node.js (see Development).

## Install

**As a Blender add-on:** build the add-on zip with Blender's own extension builder, then install it:

```sh
python3 tools/build_extension.py --blender PATH_TO_BLENDER   # writes dist/spindle-<version>.zip
python3 tools/build_extension.py --check                     # also installs it into a throwaway Blender profile
```

- **Windows, macOS and Linux, from Blender:** *Edit › Preferences › Get Extensions*, then the menu at the top
  right, *Install from Disk…*, and pick the zip. On macOS, Preferences is in the *Blender* menu.
- **From a terminal:** `blender --command extension install-file -r user_default -e dist/spindle-<version>.zip`.
  Blender is `blender.exe` in its folder on Windows and `/Applications/Blender.app/Contents/MacOS/Blender` on
  macOS.
- **While developing:** link the `spindle/` folder into Blender's extensions folder instead.

Only Linux is tested so far. The zip holds pure Python, so the same file should install on Windows and macOS;
reports are welcome. Spindle adds:

- *File › Import › Spindle scene (.json)*, and *Game file (Spindle readers)*, whose side panel shows the chosen
  reader's options (the R&C game profile, the Killzone 3 RTTI schema and archive entry, shared inputs, the texture
  folder) and names any required one still missing ([docs/core.md](docs/core.md#importing-in-blender));
- *File › Export › glTF for Godot (.glb)*;
- preferences for your game folder and default export folder.

**For headless use,** nothing needs installing. Point Blender at the CLI script.

**Releases** are on the [releases page](https://github.com/undecuple/spindle/releases); what changed in each, and what has merged since, is in [CHANGELOG.md](CHANGELOG.md).

## Quick start

```sh
nix develop ./nix          # pinned Blender and Python; or put Blender 5.2.2 from blender.org on PATH

# List the installed readers
blender -b --factory-startup --python-exit-code 1 -P spindle/core/cli.py -- readers

# Build a neutral scene file and export it for Godot
blender -b --factory-startup --python-exit-code 1 -P spindle/core/cli.py -- scene scene.json out.glb --blend out.blend

# Read one of your own game files through a reader, then export it
blender -b --factory-startup --python-exit-code 1 -P spindle/core/cli.py -- read <title>.<reader> INPUT out.glb
```

Exit codes:
- `0`: done;
- `1`: the build or export failed, including an output that can't be written;
- `2`: bad arguments, an unknown reader, missing input, reader options that are unknown, missing or outside their
  choices, an input the reader refuses, a scene that fails validation, or a texture file the scene names that is
  missing, a folder or can't be read.

Readers take their options as `--option KEY=VALUE` (for example `--option game=rc1`); the same names appear in the
import dialog.

## Writing a reader

A reader is a function from a file path to a neutral scene, registered by its title's package:

```python
# spindle/formats/demo/__init__.py
from ...core.registry import Reader

def read_level(path, options):
    return {"schema": "spindle/scene", "version": 1, "units": {"up": "Y", "scale": 1.0},
            "meshes": [...], "objects": [...]}

def register_readers(registry):
    registry.add(Reader(id="demo.level", title="demo", label="Demo level",
                        extensions=(".lvl",), read=read_level))
```

Readers:
- read only the file they're given;
- never write next to it;
- hold no keys;
- bring their own synthetic test fixtures.

The full scene format, the reader API and the export settings are in **[docs/core.md](docs/core.md)**. To load the exports in Unity instead of Godot, see **[docs/unity.md](docs/unity.md)**.
The Ratchet & Clank readers (`rc.level`, `rc.actor`, `rc.hd_actor`) are described in
[docs/formats-rc.md](docs/formats-rc.md).

## Development

```sh
nix develop ./nix -c tests/run.sh     # schema and registry tests, then a headless Blender round trip
nix flake check ./nix                 # the same, inside the Nix build sandbox
```

**Without Nix** (any OS with Python 3 and Node.js 18+; tested on Linux only):

```sh
python3 tests/run.py --blender PATH_TO_BLENDER    # or set SPINDLE_BLENDER, or have blender on PATH
```

`tests/run.py` runs the same checks as `nix flake check`: the unit tests, then every `tests/blender_*.py` suite,
each followed by the Khronos glTF validator over what it exported, plus the Killzone 3 CLI test (where bash exists).
The validator is the same pinned package as in `nix/flake.nix`, downloaded once into your cache folder and checked
against its SHA-512 before use. Blender 4.2 or later runs; a version other than the tested 5.2.2 gets a warning
(`--strict-version` refuses it). A test fails if `tests/run.py` and the flake ever disagree.

`tests/run.sh` runs the same steps inside the Nix shell. The steps come from one inventory, `tests/suites.json`, which
`nix/flake.nix` reads too: every `tests/test*.py` runs with the unit tests, every `tests/blender_<name>.py` is a
headless Blender suite of that name, and the other scripts are listed there with what they need. `tests/run.py --list`
prints the steps. Among the Blender suites:
- the core round trip: builds a synthetic scene, exports it, checks the GLB, re-imports it, and installs and removes the add-on;
- the installed add-on zip: imports through its *Game file* operator with each reader's options, and the CLI's exit 2 for bad options;
- the shared tools;
- the Ratchet & Clank readers on their synthetic fixtures.

The `godot-import` step (needs Godot 4: the Nix shell's pinned 4.7, `$SPINDLE_GODOT` or `godot` on `PATH`) exports
synthetic scenes and imports them into a throwaway project with a headless Godot. It checks what the glTF validator
can't: that shared meshes stay one Mesh resource, that custom properties arrive as node metadata, that a skinned
mesh keeps its skin and skeleton, that each clip lasts as long as its source keys at any frame rate, and that the
colour sidecar sits beside the GLB. It checks clip lengths only: whether Godot's import keeps every intermediate key
of a fast clip depends on the port's import settings and is checked on the Loom side. Blender and Godot run there
with a private home, XDG folders and Python user folder inside the step's output folder, and without any
`BLENDER_USER_*` variable, so your own Godot and Blender settings are never read or written. A reused output folder
starts clean: the step deletes only the `src/` and `project/` folders its mark records it made (each folder's device,
inode and a random nonce kept in an owner file inside it must all match), never through a link, and refuses anything
else. Its logs are written inside `src/logs/`, never through a link. An import Godot marks `valid=false` fails the
check.

Every step runs with such a private home, in a process group of its own, and is stopped after `--timeout` seconds
(default 3600). Ctrl+C, SIGTERM, SIGHUP or SIGQUIT to `tests/run.py` stops the running step and everything in its
group, and nothing else, then exits non-zero with the outputs kept; whatever a step leaves running when it exits is
stopped too. On Linux a step's leader (only the leader, not what it started) also dies with the runner if the
runner is killed outright. A step's log that is a link is refused, not written through. On macOS the runner can't
list a step's group, so what a step leaves running gets SIGTERM and then SIGKILL with no grace. On Windows (not yet
tested there) a stop is `taskkill /T /F` on the step's process tree.

| Path | Contents |
|---|---|
| `spindle/core/` | Schema, reader registry, scene builder, Godot export, CLI, UI |
| `spindle/formats/<title>/` | Per-title readers and their synthetic fixtures |
| `tests/` | Synthetic fixtures, unit tests, the Blender round trip, and `run.py`, the runner without Nix |
| `tools/` | `build_extension.py`: the add-on zip, through Blender's extension builder |
| `docs/` | Core documentation and the art sources (`docs/assets/make_art.py`) |
| `nix/` | The pinned toolchain |

For a guided tour of the code, with diagrams of the pipeline, the reader registry and the tests, see
**[docs/code-map.md](docs/code-map.md)**.

## Ground rules

- **No game data in this repository,** ever: no extracted assets, captures, keys or real file hashes. Tests are synthetic.
- **Your own copy only.** Spindle reads files you supply from games you own. It does not decrypt, download or distribute game content.
- **It's a tool, not a runtime.** The Godot ports ship native code plus Godot. Spindle prepares and edits their data during development and in the player's local build.

## Status

**Spindle is in early development.** The PS3 core is ready; readers per game are listed in [docs/games.md](docs/games.md).

**The core:**
- the scene format, registry, Blender build, Godot export, CLI and add-on shell;
- texture slots with per-axis wrap, alpha compare, blend and depth state;
- vertex-colour spaces, raw skin weights and per-instance colours;
- cameras and object animation;
- shared helpers for winding, placement, read-back checks, control groups, batch runs with a conversion
  cache, and change reports between two conversion outputs.

**Readers:** Ratchet & Clank levels, models, textures and materials (`rc.level`, `rc.hd_actor`, `rc.actor`). Killzone 3 is in progress.

**Contributing:** see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). Outside projects Spindle uses or ports from are credited in [CREDITS.md](CREDITS.md).

---

<sub>PlayStation is a registered trademark of Sony Interactive Entertainment Inc. Blender is a registered trademark of
the Blender Foundation. Godot is a trademark of the Godot Foundation. Game titles are trademarks of their respective
owners. Spindle is an independent project, not affiliated with or endorsed by any of them, and it contains no
material from them.</sub>
