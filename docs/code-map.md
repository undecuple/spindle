# Code map

A guide to Spindle's code for a first-time reader: what each part does, where it starts, what it reads and writes,
and how the parts connect. The user-facing overview is the [README](../README.md). The scene format and reader API
are in [core.md](core.md), the shared helpers in [tools.md](tools.md), and each game's status in
[games.md](games.md).

## The pipeline

Everything in Spindle serves one path. A **reader** turns one of the player's own files into a **neutral scene**:
plain, validated data with no Blender and no game format in it. The **core** builds that scene in Blender and
exports glTF that Godot imports as is. Readers never touch Blender, and the core never sees a game format.

```mermaid
flowchart LR
    A["Your own game file"] --> B["Title reader<br/>formats/title/"]
    B --> C["Neutral scene<br/>dict, schema v1"]
    C --> V{"schema.validate"}
    V -->|valid| D["Blender scene<br/>build.py"]
    V -->|invalid| X["Exit 2:<br/>names the bad field"]
    D --> E["Godot glTF .glb<br/>export.py"]
    D -.->|"--blend"| F["Editable .blend"]
    E -.->|tests only| G["Khronos glTF validator"]
```

| Step | Code | Reads | Writes |
|---|---|---|---|
| Read | a reader's `read(path, options)` in [`spindle/formats/<title>/`](../spindle/formats) | the one input file (and files it names, such as an RTTI schema given as an option) | decoded textures, into a folder you choose (never next to the input; an existing file there is never replaced) |
| Validate | `validate(scene)`, then `check_textures(scene, folder)` in [`core/schema.py`](../spindle/core/schema.py) | the scene dict, and whether its texture files exist and open | nothing; raises `SchemaError` naming the field, or the texture file and the material slots that use it |
| Build | `build(scene, folder)` in [`core/build.py`](../spindle/core/build.py) | the scene and its texture files | one new Blender collection |
| Export | `export_gltf(path, collection)` in [`core/export.py`](../spindle/core/export.py) | the collection | the `.glb`, plus a sidecar file for per-instance colours unless `--instance-colors inline` |
| Save (optional) | [`core/cli.py`](../spindle/core/cli.py) `--blend` | the Blender scene | an editable `.blend` |

## How a reader plugs in

Each title has a package under `spindle/formats/`. It defines `register_readers(registry)`, which adds one
`Reader` per kind of file it reads. The add-on, the CLI and the tests all find readers the same way:
`load_formats()` imports every package under `formats/` and calls its hook. A reader's id is `<title>.<name>`,
for example `kz3.level`.

```mermaid
flowchart TD
    P["formats/title/__init__.py<br/>register_readers"] -->|"registry.add(Reader)"| R["core/registry.py<br/>registry"]
    L["load_formats"] -->|imports every package| P
    R --> CLI["CLI: read title.reader"]
    R --> UI["File › Import ›<br/>Game file"]
    CLI --> CORE["validate, build, export"]
    UI --> CORE
```

A `Reader` carries `id`, `title`, `label`, `extensions`, `read`, an optional `description`, and `options`: the
string options it accepts, each declared as an `Option` (help, required or not, default, choices, and whether the
import dialog shows a list, a file or folder field, or text). They are passed as `--option KEY=VALUE` on the command
line and set in the import dialog. Both go through `run_reader()`, which checks the options against the declaration
before the reader runs and reports a reader's `ValueError` as its refusal.
The example in [core.md](core.md#adding-a-reader-formatstitle) is the smallest complete reader.

## Two ways to run

The same core runs inside Blender's window, as an add-on, and headless, from a script. A port's local build uses
the headless way, on the player's machine, from the player's own files.

```mermaid
flowchart LR
    subgraph UI["In Blender"]
        U1["File › Import<br/>scene or game file"]
        U2["File › Export<br/>glTF for Godot"]
        U3["Sidebar ›<br/>Spindle panel"]
        U4["Preferences<br/>game and export folders"]
    end
    subgraph HL["Headless: blender -b -P core/cli.py"]
        H1["readers"]
        H2["scene SCENE.json OUT.glb"]
        H3["read title.reader IN OUT.glb"]
    end
    UI --> C["spindle/core"]
    HL --> C
```

Headless exit codes: 0 done; 1 the build or export failed (an output that can't be written included); 2 bad
arguments, an unknown reader, a missing input, options that do not fit the reader, an input the reader refuses, a
scene that fails validation, or a texture file it names that is missing, a folder or can't be read.

## The add-on shell

| File | What it is |
|---|---|
| [`spindle/__init__.py`](../spindle/__init__.py) | The add-on entry point: `bl_info`, and `register()`, which registers the UI and sidebar and loads every reader |
| [`spindle/blender_manifest.toml`](../spindle/blender_manifest.toml) | The Blender extension manifest (id `spindle`, Blender 4.2 or later, GPL-3.0-or-later, file permissions) |
| [`spindle/core/ui.py`](../spindle/core/ui.py) | Preferences (game folder, export folder) and four operators: `spindle.import_scene` (a neutral scene `.json`), `spindle.import_game` (a game file through a chosen reader, with that reader's options in the dialog), `spindle.import_option_from_browser` (the button next to a file or folder option: copies the import browser's selection into it, through `browser_path()`), `spindle.export_godot` (glTF for Godot). `wrap_chars()` wraps the dialog's help and problem text to the side panel's width |
| [`spindle/core/sidebar.py`](../spindle/core/sidebar.py) | *View3D › Sidebar › Spindle*: the scenes that have a camera, the armatures, and a button per bone collection. Operators `spindle.change_scene` and `spindle.select_controls` |

## The core: spindle/core/

Game-agnostic. Modules marked "no" run in plain Python, without Blender.

| Module | What it does | Entry points | Needs Blender |
|---|---|---|---|
| [`schema.py`](../spindle/core/schema.py) | The neutral scene format ("spindle/scene", version 1): its documentation and validator | `validate(scene)`, `check_textures(scene, folder)`, `texture_path(tex, folder)`, `SchemaError`, `mask_cutoff(compare, cutoff)` | no |
| [`registry.py`](../spindle/core/registry.py) | Readers, their declared options and inputs, and how title packages register them; the option check the CLI and the import dialog share | `Reader`, `Option`, `Inputs`, `registry`, `load_formats()`, `run_reader()`, `check_options()`, `declared_inputs()`, `RegistryError` | no |
| [`files.py`](../spindle/core/files.py) | The files a reader writes beside the conversion (decoded textures): created once, reused when the bytes match, never overwritten | `write_once(path, data)`, `Conflict` | no |
| [`build.py`](../spindle/core/build.py) | Builds a scene into one new collection: textures, materials (Principled BSDF), meshes, skins, armatures, animations (one action per clip, on NLA tracks), instanced objects; Y-up sources become Blender's Z-up | `build(scene, folder)` | yes |
| [`export.py`](../spindle/core/export.py) | glTF export tuned for Godot 4.7; skips any option the running Blender lacks and reports it; a failed export leaves the scene and any earlier sidecar as they were | `export_gltf(path, collection, instance_colors=...)` | yes |
| [`cli.py`](../spindle/core/cli.py) | The headless commands `readers`, `scene` and `read`; `--record` lists what a build wrote, for the cache | `main(argv)` | yes |
| [`readback.py`](../spindle/core/readback.py) | Read-back checks on a built or reopened scene (finite coordinates, armatures, animation ranges, weights); also a script on a `.blend` | `verify(scene)` | yes |
| [`combine.py`](../spindle/core/combine.py) | Combines finished OBJ, GLB and glTF exports into one `.blend`, a collection per source, textures packed | `combine(sources, output)`; a script | yes |
| [`compare.py`](../spindle/core/compare.py) | Reports what changed between two conversion outputs (before and after a reader or export change): added and removed assets, and per asset its meshes, materials, textures, skins, animations and nodes; text or JSON, exit 1 on a difference | `compare(before, after)`; `python3 spindle/core/compare.py BEFORE AFTER` | no |
| [`batch.py`](../spindle/core/batch.py) | Runs many reads or scene builds from a JSON job list, a fresh Blender process each, with a read-back of each saved `.blend`; builds into a staging folder and publishes only a set that passed; through the conversion cache unless `--no-cache` | `run(jobs, cache=...)`; `python3 spindle/core/batch.py JOBS.json` | no (it starts Blender) |
| [`cache.py`](../spindle/core/cache.py) | The conversion cache: keys jobs by the reader's declared source identity and input files (missing companions included), options and tool version, keeps copies of their outputs, checks every copy's hash and replaces only files it wrote itself | `Cache(folder)`, `Cache.key(job)` | no |
| [`placement.py`](../spindle/core/placement.py) | Patches 4x4 float placement records in place, for writing edits back without touching other fields | `patch_position`, `patch_basis`, `source_matrix`, `basis_editor` | only `basis_editor` |
| [`winding.py`](../spindle/core/winding.py) | Opt-in face-winding repair for formats whose winding is unreliable | `orient()`, `edge_conflicts()` | no |
| [`rig.py`](../spindle/core/rig.py) | Puts named bone subtrees (for example Jaw, Head) into bone collections; sets and reads Pose Mode bone selection on Blender 4 and 5 | `organize_controls(armature, groups)`, `select_pose_bone`, `pose_bone_selected` | yes |

The helpers (`readback`, `combine`, `compare`, `batch`, `cache`, `placement`, `winding`, `rig`, `sidebar`) are described in
[tools.md](tools.md).

## The readers: spindle/formats/

Each title's readers, their format notes and their synthetic test fixtures. The readers emit only the neutral
scene. The list a given copy has installed: `blender -b -P spindle/core/cli.py -- readers`.

| Package | Readers | Parts |
|---|---|---|
| [`kz3/`](../spindle/formats/kz3) | `kz3.level` | [`rttibin.py`](../spindle/formats/kz3/rttibin.py) decodes `.core` files with the RTTI schema the player dumps from their own executable (`--option rtti=PATH`); [`sources.py`](../spindle/formats/kz3/sources.py) reads them from the game's PSARC archive or an extracted folder; [`geometry.py`](../spindle/formats/kz3/geometry.py) the vertex and index arrays; [`textures.py`](../spindle/formats/kz3/textures.py) the texture payloads, written as DDS; [`level.py`](../spindle/formats/kz3/level.py) turns a level into the neutral scene and names its texture files after the level. Notes: [formats-kz3.md](formats-kz3.md) |
| [`rc/`](../spindle/formats/rc) | `rc.level`, `rc.actor`, `rc.hd_actor`, `rc.collision` | Ten game profiles. [`binary.py`](../spindle/formats/rc/binary.py) big-endian reads and PSARC archives; [`hd.py`](../spindle/formats/rc/hd.py) and [`hd_actors.py`](../spindle/formats/rc/hd_actors.py) the HD collection's levels and Moby models; [`ighw.py`](../spindle/formats/rc/ighw.py), [`actors.py`](../spindle/formats/rc/actors.py) and [`materials.py`](../spindle/formats/rc/materials.py) the later games' levels, actors and shader materials; the `tod_*.py` files the Tools of Destruction parts ported from Insomniac_Blender (credited in [CREDITS.md](../CREDITS.md)); [`textures.py`](../spindle/formats/rc/textures.py) texture decoding; [`neutral.py`](../spindle/formats/rc/neutral.py) records to the neutral scene; [`local_checks/`](../spindle/formats/rc/local_checks) opt-in checks against your own copy that tests and CI never run. Notes: [formats-rc.md](formats-rc.md) |
| [`kz2/`](../spindle/formats/kz2) | none yet | A placeholder: Killzone 3 comes first ([games.md](games.md)) |

## Tests: tests/

Every test uses synthetic data it makes itself; there is no game data in the repository.

```mermaid
flowchart LR
    F["Synthetic fixtures<br/>fixture.py, kz3_fixture.py,<br/>rc_fixtures.py"] --> U["Unit tests test_*.py<br/>plain Python"]
    F --> S["Blender suites<br/>blender_*.py"]
    F --> K["kz3_cli.sh<br/>the CLI end to end"]
    F --> G["godot_import.py<br/>Godot 4.7 imports the exports"]
    S --> O["Exported .glb and .gltf"]
    K --> O
    G --> O
    O --> V["Khronos glTF validator<br/>gltf_validate.js"]
    U --> N["nix flake check<br/>or tests/run.py"]
    V --> N
    G --> N
```

| File | What it covers |
|---|---|
| [`test_core.py`](../tests/test_core.py), [`test_tools.py`](../tests/test_tools.py) | The schema, the texture-file check ([core.md](core.md#headless-use-a-ports-local-build)), the registry, and the winding, placement and batch helpers, without Blender |
| [`test_alpha.py`](../tests/test_alpha.py) | The alpha cutoff rule (`mask_cutoff`) against every byte, without Blender |
| [`test_compare.py`](../tests/test_compare.py) | The change report on synthetic glTF, scene, texture and sidecar files, without Blender |
| [`test_cache.py`](../tests/test_cache.py), [`blender_cache.py`](../tests/blender_cache.py) | The conversion cache: with a stand-in for Blender, then with real builds |
| [`test_kz3.py`](../tests/test_kz3.py), `test_rc_*.py` | Each reader on synthetic files, without Blender |
| [`test_damage.py`](../tests/test_damage.py) | Every reader on damaged copies of those files, from a fixed seed: a scene or a refusal in one line, never another error |
| [`test_credits.py`](../tests/test_credits.py) | CREDITS.md agrees with every file's own licence header |
| [`test_rig.py`](../tests/test_rig.py) | The Pose Mode selection helpers against stand-ins for Blender 4's and 5's bone API, without Blender |
| [`test_run.py`](../tests/test_run.py) | `tests/run.py` and the flake run the same suites, commands and validator pin; every step's (and the Blender version check's) private home, XDG and Python folders without `BLENDER_USER_*`; a step past `--timeout`, or SIGTERM, SIGINT, SIGHUP or SIGQUIT to the runner, stops the step's group and nothing else, even when a signal comes during a stop; a signal during a timeout stop still reaches the whole group's KILL, and one at a handoff still stops the step; a killed runner takes its step's leader down (Linux), and a failed prctl warns; what a step leaves running is stopped; a reaped step is never signalled; an ignored SIGCHLD doesn't hide a failure; a step or validator log that is a link is refused; SIGBREAK is a stop signal where it exists; steps start from the main thread only; the Windows stop, with stand-ins |
| [`test_godot_import.py`](../tests/test_godot_import.py) | `godot_import.py` as a process, with stand-ins for Blender and Godot and decoy home folders: a private home and XDG folders for both tools (and the real Godot writes nothing in the decoys, when there is one), a reused output folder starts clean; a folder the mark doesn't name, one swapped in at the recorded inode (the owner nonce differs), a missing, linked or non-file owner file, a forged, linked, swapped or another user's mark, and links for the output folder, its parent, `src/` or `project/` are refused with nothing deleted; a path vanishing between checks exits 2; a failure after clearing names what was cleared; a signal while claiming waits for the mark; the new mark's name is random; no log is written through a link; `valid=false` import metadata fails; a timeout or a stop signal (SIGBREAK where there is one) stops the running child, even when a signal comes during a stop (it waits for the kill) or anything ends the wait; an ignored SIGCHLD doesn't hide a failure; a failed prctl warns; undecodable logs, nodes keyed by path. Some tests run the step through a wrapper that changes one call to place a race or a signal |
| [`blender_roundtrip.py`](../tests/blender_roundtrip.py) | The core round trip in Blender: build, export, check the GLB, re-import, install and remove the add-on |
| [`blender_timing.py`](../tests/blender_timing.py), [`timing_check.py`](../tests/timing_check.py), [`test_timing_check.py`](../tests/test_timing_check.py) | Clips at several frame rates in one scene keep their source times, keys and durations in the GLB; interior peaks off the 30 Hz grid at 25, 24 and 30000/1001 fps keep their exact time and value; the timing evidence (each clip's source rate and key times, bound to the GLB's SHA-256) checked by digest, timestamps and peak guards, with a flattened peak, off-grid and out-of-order keys and a stale report each refused by its own guard ([core.md](core.md#clip-timing)) |
| [`skin_check.py`](../tests/skin_check.py), [`test_skin_check.py`](../tests/test_skin_check.py), [`blender_skin.py`](../tests/blender_skin.py) | The two-joint skin check ([core.md](core.md#skin-check)): a scalar reference, the guards and their controls; without Blender against a glTF written from the reference and against Godot's view; then the real export, with every control rejected by its own guard before any pose is evaluated; the `godot-import` step runs it again on Godot's import, posed at the export's keys |
| [`blender_addon.py`](../tests/blender_addon.py) | The installed extension zip: R&C and Killzone 3 imports through its *Game file* operator with and without their required options, the dialog's rows, how its panel is drawn (full labels, path fields with the use-selection button, text wrapped to the panel's width), the use-selection button against a stand-in browser, and the CLI's exit 2 for bad options, malformed input and texture files it can't use, and its exit 1 in one line for an output it can't write or a texture that disappears during the build |
| [`blender_materials.py`](../tests/blender_materials.py) | Texture images and alpha tests in materials: one file in two colour spaces, later imports leaving earlier materials alone, and `GEQUAL` and `GREATER` cutoffs checked byte by byte in the GLB and the preview |
| [`blender_tools.py`](../tests/blender_tools.py), [`blender_combine.py`](../tests/blender_combine.py), [`blender_rc.py`](../tests/blender_rc.py) | The helpers (and the change report on real exports), the combiner, and the R&C readers through the core |
| [`kz3_cli.sh`](../tests/kz3_cli.sh), [`check_kz3_glb.py`](../tests/check_kz3_glb.py) | The Killzone 3 reader through the headless CLI, and checks on what it exported |
| [`godot_import.py`](../tests/godot_import.py), [`godot_check.gd`](../tests/godot_check.gd) | What Godot 4.7 makes of the exports: the core fixture, clips at 15, 30 and 60 fps, a Killzone 3 and an R&C level go through the CLI, then a headless Godot imports and instantiates them; checks valid import metadata, shared Mesh resources, extras as metadata, the skin and its skeleton's bones, each clip's length and the colour sidecar beside the GLB. Blender and Godot get a private home, XDG and Python folders under the output folder and no `BLENDER_USER_*`; the step's mark records the device, inode and owner nonce of the only two folders it made there (`src/`, `project/`), and the next run clears just those, through one descriptor of the output folder and never through a link, with signals held; logs go in `src/logs/`; each tool run is waited for with signals held (the step polls it, so no signal interrupts subprocess's own wait), has a timeout and is stopped on a stop signal or anything else that ends the wait |
| [`gltf_validate.js`](../tests/gltf_validate.js), [`glb.py`](../tests/glb.py) | The validator over every exported file, and a small GLB reader for test assertions |
| [`suites.json`](../tests/suites.json), [`suites.py`](../tests/suites.py), [`test_suites.py`](../tests/test_suites.py) | The test inventory every runner reads, and the test that every file in `tests/` is in it and every runner runs exactly it |
| [`run.sh`](../tests/run.sh), [`run.py`](../tests/run.py) | Run everything in the inventory: `run.sh` in the Nix shell (it calls `run.py`), `run.py` without Nix (any Blender 4.2+, the system's Node.js). Every step gets a private home, XDG and Python folders under the output folder. Each step runs in its own process group with a per-step `--timeout`; a stop signal stops that group by its own id (TERM, 10 s, KILL; held signals never cut a stop short, and a signal between the wait and a stop still stops the step) and exits 128 + the signal; leftovers are stopped after the step exits (on macOS TERM then KILL, no grace); on Linux the step's leader dies with the runner; logs are never written through a link; SIGCHLD is reset while it runs |

The steps come from one inventory, [`tests/suites.json`](../tests/suites.json), which `run.py` (and so `run.sh`) and
the flake read: `core` runs every `tests/test*.py`; each `tests/blender_<name>.py` is its own step and Nix check
`<name>`; the scripts it lists (`kz3-cli`, `godot-import`) are steps and checks of their own, with what they need (Blender, bash,
Godot, network or game files; a runner skips a step whose needs are missing, with the reason). A new unit test or
Blender suite is picked up by its name alone. Any other new file in `tests/` must be listed there, as a script or as
support, or `test_suites.py` fails. `python3 tests/suites.py` prints the inventory.

## Everything else

| Path | What it is |
|---|---|
| [`nix/`](../nix) | The pinned toolchain: Blender 5.2.2 LTS, Python, Node.js, the glTF validator and, for tests only, Godot 4.7; `nix flake check ./nix` runs every step of the test inventory (`core`, each Blender suite, `kz3-cli`, `godot-import`) |
| [`tools/build_extension.py`](../tools/build_extension.py) | Builds the installable add-on zip with Blender's own extension builder; `--check` installs it into a throwaway Blender profile |
| [`docs/`](.) | This map, [core.md](core.md), [tools.md](tools.md), [games.md](games.md), the format notes, [unity.md](unity.md) (loading the exports in Unity), [project.md](project.md) (scope and outside code), and the art sources in [`assets/`](assets) |
| [`CREDITS.md`](../CREDITS.md), [`LICENSE`](../LICENSE) | Outside code and references; GPL-3.0-or-later |

## Where to start

- **Adding a reader:** [core.md](core.md#adding-a-reader-formatstitle), then a package under `spindle/formats/`
  with synthetic fixtures and tests modelled on `tests/test_kz3.py` and `tests/kz3_fixture.py`.
- **Changing the scene format:** [`schema.py`](../spindle/core/schema.py) and [`build.py`](../spindle/core/build.py),
  as an optional field with a default and a test.
- **Changing the export:** [`export.py`](../spindle/core/export.py), checked by `tests/blender_roundtrip.py`,
  `tests/blender_timing.py`, `tests/blender_skin.py` and the validator.
