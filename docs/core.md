# The core

`spindle/core/` is the game-agnostic part of the add-on. A per-title reader turns the player's own files into a
**neutral scene**. The core builds that scene in Blender and exports glTF tuned for Godot 4.7. Nothing in the core
knows a game format.

| Module | What it does | Needs Blender |
|---|---|---|
| `schema.py` | The neutral scene format: its documentation, `validate()` and `check_textures()` | no |
| `registry.py` | `Reader`, the `registry`, and `load_formats()`, which finds `formats/<title>/` packages | no |
| `files.py` | `write_once(path, data)` for the files a reader writes beside the conversion, such as decoded textures: created once, reused when the bytes match, never overwritten | no |
| `build.py` | `build(scene, folder)`: textures, materials, meshes, skins, skeletons, animations and instanced objects in a new collection | yes |
| `export.py` | `export_gltf(path, collection)` with the Godot settings | yes |
| `cli.py` | Headless commands for local builds and tests | yes |
| `ui.py` | Preferences (game folder, export folder) and the File > Import / Export entries, with the import dialog's reader options | yes |

## Blender

The repo's nix shell pins Blender through the same nixpkgs revision as godot-port-tools. That gives Blender 5.2.2 LTS:

```sh
nix develop ./nix            # blender and python3
```

The add-on declares Blender 4.2 or later, both in `bl_info` and in `blender_manifest.toml`. Only the pinned 5.2.2 is
tested. The exporter skips any glTF option the running Blender lacks, and reports which ones it skipped.

To install by hand, zip the `spindle` folder and install it from Blender's preferences, or symlink it into
Blender's add-on folder.

## Headless use (a port's local build)

```sh
blender -b --factory-startup --python-exit-code 1 -P spindle/core/cli.py -- readers
blender -b --factory-startup --python-exit-code 1 -P spindle/core/cli.py -- scene SCENE.json OUT.glb [--blend OUT.blend]
blender -b --factory-startup --python-exit-code 1 -P spindle/core/cli.py -- read kz3.level INPUT OUT.glb [--option KEY=VALUE]
```

Exit codes:
- 0: done;
- 1: the build or export failed, including an output that can't be written (a full disk, a folder that can't be
  written, a path taken by a folder). For the colour sidecar and the `--record` file the message is one line, without
  a traceback;
- 2: bad arguments, an unknown reader, a missing input, reader options that do not fit the reader (unknown, missing
  or outside their choices), an input the reader refuses (malformed, or an option value it cannot use), a scene
  that fails validation, or a texture file the scene names that can't be used. The message is one line, without a
  traceback, also when the `--record` file can't be written either.

**Texture files.** After validation and before the build, `schema.check_textures(scene, folder)` checks every texture
the scene names (from a scene file or a reader; relative paths from the scene file's or the input's folder): the file
must exist and be a regular file that opens for reading. A missing file (or a broken link), a folder, a FIFO or
device, or a file without read permission exits with 2, in one line that names the texture, its resolved path and
the material slots that use it (`materials[0] "wall" base_color_texture`, `materials[0] "wall" textures[0] "glow"
(emission)`, or "used by no material"). Only the file is checked, not its contents: a file that opens but isn't an
image Blender can decode is left to the build. The check and the build are not one step, so a file that goes
missing or unreadable after the check, while the build loads it, is a build failure: exit 1 in one line ("export
failed", naming the texture and the file).

## Importing in Blender

*File › Import › Game file (Spindle readers)* opens a file browser. Its side panel has the reader list and, below it,
the selected reader's options, as the reader declares them, each with its name on its own line above its field: a
list for options with fixed choices (such as the R&C game profile), and a text field for the rest (such as an archive
entry or a `;`-separated list of shared cores). Required options are marked "(required)"; *Explain the options* shows
each option's help. Until every required option has a value, the panel lists what is missing, and Import reports it
instead of reading. Help and problem text wraps to the panel's width, so widening the panel gives longer lines.

Options that are a file or a folder (such as the Killzone 3 RTTI schema or a texture folder) are text fields with a
button next to them, since Blender cannot open a second file browser from inside the import one. Type or paste the
path, or pick it in the browser you are already in:

- a file: open its folder in the browser, click the file once, then press the file button next to the option. The
  option gets the folder plus the file name.
- a folder: open the folder in the browser, or click a folder in the list once, then press the folder button. The
  option gets the selected folder, or the open one when no folder is selected.

Then select the game file itself and press Import. A relative path (`//...`) is read from the open `.blend` file's
folder, as elsewhere in Blender.

The dialog and the CLI check options with the same code (`registry.run_reader`), so an option that works as
`--option KEY=VALUE` works in the dialog under the same name. From a script, pass options as name and value:

```python
bpy.ops.spindle.import_game(filepath="/path/to/PS3arc.psarc", reader="rc.level",
                            options=[{"name": "game", "value": "rc1"}, {"name": "texture_dir", "value": "/tmp/tex"}])
```

A script's options are exactly the ones it passes; values typed into the dialog earlier are not added to them.

## Adding a reader (formats/<title>/)

A title's package defines `register_readers(registry)`, and the core imports it on start:

```python
# spindle/formats/demo/__init__.py
from ...core.registry import Option, Reader

def read_level(path, options):
    scene = {"schema": "spindle/scene", "version": 1, "name": "level",
             "units": {"up": "Y", "scale": 1.0}, "meshes": [...], "objects": [...]}
    return scene

def register_readers(registry):
    registry.add(Reader(id="demo.level", title="demo", label="Demo level",
                        extensions=(".lvl", ".pak"), read=read_level,
                        options={"game": Option("game profile", required=True, choices=("demo1", "demo2")),
                                 "entry": Option("the level's path in a .pak", required_for=(".pak",)),
                                 "textures": Option("folder for decoded textures", kind="folder")}))
```

**Reader ids** look like `<title>.<name>`, in lower case.

**Options.** A reader declares every option it reads, by name (lower case, digits and `_`), as an `Option`:

| Field | Meaning |
|---|---|
| `help` | One line for the docs and the dialog's *Explain the options* |
| `required` | The reader cannot run without it |
| `required_for` | Required only for inputs with these extensions, such as `(".psarc",)` |
| `env` | An environment variable that stands in for a missing required option |
| `default` | What the reader uses when it is not given; shown, never filled in (the reader applies its own default) |
| `choices` | The allowed values, lower case; matched without regard to case. The dialog shows a list |
| `kind` | `text` (default), `file` or `folder`: how the dialog shows it |
| `label` | The dialog's name for it (default: the name, capitalised) |

A plain string instead of an `Option` declares an optional text option with that help. Before `read` runs, the core
refuses unknown option names, missing required options and values outside the choices, with one message naming
each. Values reach `read` as the strings given; an empty one counts as not given and is left out. A `ValueError` from
`read` (a malformed input, an option value the reader cannot use) is reported as the reader's refusal: exit 2 on the
command line, an error report in Blender.

**Inputs.** A reader that opens more than the input itself declares it, for the batch runner's conversion cache, with
`inputs=` on its `Reader`: a function `inputs(path, options)` returning `Inputs(source, files)`.
- `source` is the logical identity of what is read, in the terms the output uses: a KZ3 level's core name (it names
  the scene's root), an R&C level's folder and file name. The same bytes under another name are another source.
- `files` lists every file the read may open, present or not: companion archives, an HD level's whole file set,
  a core's `.corestream`. A missing optional companion is part of the result, so adding it later counts as a change.

Without `inputs`, the cache takes the input's file name, the input and its same-stem companions. Option values
that name files, and `SPINDLE_*` variables, are covered either way (see [tools.md](tools.md#the-conversion-cache)).

**A reader:**
- reads only the file it's given;
- never writes into the player's folder;
- writes the files it does write (decoded textures) with `files.write_once`, under names that say which source
  they came from, so a shared folder never has a file replaced: one with the same bytes is reused, one with other
  bytes stops the read;
- declares every file it reads beyond the input (`inputs`), so a cached conversion never misses a change;
- holds no keys;
- returns a scene that passes `schema.validate()`.

**Tests and fixtures.** Each title brings its own synthetic fixtures and tests. No game data goes in the repo.

## The neutral scene

The full format is in the docstring of `schema.py`. The main points:

- **Units and axes.** `units.up` is `"Y"` or `"Z"`, and `units.scale` is metres per source unit. The core converts Y-up sources to Blender's Z-up, and glTF export converts back to Y-up.
- **Indices.** Every reference is an index into a top-level list. Bone parents and object parents must come earlier in their lists, so the build is a single pass with no cycles.
- **Instancing.** Objects that share a mesh index share one Blender mesh. The glTF file then holds the mesh once and has several nodes point at it, and Godot keeps that sharing.
- **Skins and skeletons.**
  - An object with `"skeleton"` becomes an armature.
  - A skinned mesh object (one whose mesh has `"skin"`) must name its armature object in `"armature"`: an earlier object whose skeleton is the skin's skeleton. It's parented to that armature unless it has its own parent.
  - Validation refuses a skinned mesh object with no armature, or with one that isn't compatible (an object without a skeleton, or another skeleton, whose missing bones the message names). Without its armature, the mesh would build with vertex groups but no armature modifier, and export with no skin, `JOINTS_0` or `WEIGHTS_0`.
  - Bone matrices are 4x4 rest matrices in armature space.
  - Animation tracks hold pose values in each bone's own rest frame, which is what Blender and glTF store, so they need no axis change.
- **Animations.** Each animation becomes its own action on an NLA track, and the exporter writes it as one glTF animation. Its keys keep their source times in seconds, whatever the clips' rates: see [Clip timing](#clip-timing).
- **Materials.**
  - Each material is a Principled BSDF with an optional base-colour texture and normal texture.
  - Each texture is one Blender image. An image already in the file is reused only for the same file (resolved path) in the same colour space, and a reused image keeps its name and settings. So one PNG used as an sRGB base colour and as a Non-Color normal map becomes two images, and a later import never changes the images earlier materials use.
  - `alpha_mode` `CLIP` becomes the node pair `1 - (alpha < cutoff)`, which the exporter writes as `alphaMode: MASK` with the cutoff (see [Alpha cutoff](#alpha-cutoff) for `alpha_compare`).
  - `double_sided` turns back-face culling off.
- **Properties.** An object's `properties` become custom properties, then glTF `extras`, which Godot keeps as node metadata.

## Clip timing

**Time base: seconds, from each clip's own rate.** A clip's `frames` count at its own `fps` (default 30), and one
scene may mix rates. A key at source frame `f` is exported at `f / fps` seconds:
- a clip of frames 0 to 30 at 30 fps, 0 to 60 at 60 fps or 0 to 15 at 15 fps lasts one second in the glTF and in
  Godot;
- a clip starting after frame 0 keeps that offset (frames 5 to 30 at 25 fps run from 0.2 s to 1.2 s).

**In Blender** each key goes through seconds onto the clock of the scene the build runs in, `fps / fps_base` (24 fps
in a factory scene, 29.97 for 30 / 1.001), so every clip plays at its source speed in the timeline. A key can fall
between two Blender frames. The source rate stays on the action as `spindle_fps`. Changing the scene's frame rate
after the build retimes the clips, as it does any Blender animation.

**Keys are linear,** and the exporter writes them unsampled. Each glTF key is a source key at its exact time, with
`LINEAR` interpolation, and nothing is resampled at Blender's rate. Details:
- Bones a clip doesn't key get rest keys at the clip's first and last key, so every glTF animation poses the whole
  skeleton, as a sampled export did.
- A channel with only one key, or one the exporter has to bake (a constraint, mixed interpolation), is still sampled,
  at whole Blender frames.
- Motion that comes only from constraints or drivers, with no keys of its own, isn't exported unsampled. For a rig
  edited that way, pass `export_force_sampling=True`. That samples every clip at whole Blender frames, so keys
  between frames move to the frame grid.

**In the glTF** each animation carries its source rate in `extras.spindle_fps`. Godot's importer resamples every
track at the scene's import option Animation > FPS (default 30). The length comes out right at any setting. To keep
every key, import at a rate that is a multiple of each clip's `spindle_fps`: 60 covers clips at 15, 30 and 60 fps.

**fps_base.** Blender's glTF exporter turns frames into seconds with `fps * fps_base`, not Blender's own
`fps / fps_base`. `export_gltf()` sets the reciprocal `fps_base` for the export and restores it afterwards, so glTF
times follow Blender's clock. This changes nothing at `fps_base` 1. When the pinned Blender version changes, rerun the
timing suite (`tests/blender_timing.py`, flake check `timing`): an upstream fix to the exporter's `fps_base`
conversion would make this workaround correct twice.

**Interior keys and the import rate.** Godot 4.7 resamples each clip on a grid from 0 s at its import rate (default
30 Hz), so a key between two grid points loses its value there, whatever the GLB holds: a 25 fps pulse peaking at
0.04 s comes out at about 0.83 of its height at 30 Hz. Choosing the import rate is the importer's part. Spindle's
part is to show that the GLB keeps every source key at its exact time and value, so that a rate can be chosen from
the real key times. The timing suite checks this with three clips whose peak is an interior key off the 30 Hz grid:
a 25 fps pulse (frames 0, 1, 3 and 25; the peak at 0.04 s), a 24 fps clip (peak at 7/24 s) and an NTSC clip at
30000/1001 fps (peak at 13 frames, 0.433767 s; frame 30 is 1.001 s). An NTSC rate is kept as the exact fraction
30000/1001: rounded to 30, its keys would move by up to a millisecond per second of clip.

**Timing evidence (tests only).** Beside the GLB of each scene clock, the timing suite writes `timing-*.timing.json`:
the schema `spindle-test/timing-evidence` version 1, the SHA-256 of the GLB's final bytes, and each clip's source rate
(as a fraction, `[30000, 1001]`) and source key times in seconds, worked out from the scene, not from the export.
Spindle's export writes no such file; this is evidence for the tests. `tests/timing_check.py` checks a GLB and its
evidence in three stages and stops at the first that fails:
1. **digest:** the evidence is of this schema and names the SHA-256 of these exact bytes. A report made for another
   export is stale and refused before any time is read;
2. **timestamps:** the evidence lists each clip at the source's rate and times, and the GLB's key times on each clip's
   channel are finite, non-negative, strictly increasing, on the clip's own frame grid (counted from 0 s, within
   0.00001 s) and the listed times;
3. **peak:** each peak key is interior, holds its expected value (constants in `timing_check.py`, not read from the
   scene) and is higher than both neighbouring keys.

## Skin check

`tests/skin_check.py` checks one synthetic two-joint skin against an independent scalar reference, twice: in the
exported glTF (`tests/blender_skin.py`, flake check `skin`) and as Godot imported it (the `godot-import` step). The
rig is a parent joint away from the origin and a child turned 90 degrees, with vertices weighted wholly to each and
one at 50/50, and one clip keying a bind, a midpoint and an endpoint pose.

**Stages.** The check stops at the first stage that fails, so a pose that happens to look right never passes a skin
whose structure or bind is wrong:
1. **Structure:** the skin's joints are the rig's bones, under the skinned mesh's own armature, at the rig's rest
   origins (binding); each joint's parent is the rig's and comes earlier in the joint list (parent order); every
   joint index names a joint (joint range); each vertex's weights are non-negative and sum to 1 (weight sum); each
   vertex's weights name the rig's bones in the rig's proportions (palette).
2. **Bind:** in the mesh's space, each joint's rest transform times its inverse bind matrix is the identity.
3. **Pose:** the vertex positions at the three keys match the reference.

**The reference** reads only the rig: rigid transforms as a quaternion and a translation, composed and applied with
plain vector math. The views read 4x4 matrices from what was stored: the glTF's nodes, `inverseBindMatrices`,
`JOINTS_0`/`WEIGHTS_0` and keys, or Godot's Skeleton3D rests and parents, Skin binds and mesh arrays. Godot's posed
positions are each bound bone's global pose from the Skeleton3D times the Skin's bind pose, blended by the mesh's
weights: Godot's data and skeleton, not a read-back of its GPU skinning.

**Poses are sampled at keys only.** A channel's value at a pose is its key at that time, or a value held between two
equal keys (the rest keys of [Clip timing](#clip-timing)), never an interpolated one. Godot's skeleton is posed with
those values directly, not through its imported clip, which Godot resamples at its import rate. The check makes no
claim about clips beyond the three sampled poses.

**Tolerance (experimental):** 0.00001, the largest absolute error allowed in a matrix element, a coordinate or a
weight. Godot keeps skin weights as 16-bit fractions (0.5 becomes 0.4999924), so its side also allows 1/65535 per
influence in weights and their sums, and that much of each posed position's length. With Godot 4.7.2 the 50/50
vertex lands about 0.00002 off for that reason; the export itself is within about 0.0000001.

**Controls.** Each of these copies of the export must be rejected by its own guard, before any pose is evaluated: a
swapped palette (`JOINTS_0` naming the other joint), a transposed inverse bind matrix, an invalid joint index, a
vertex with zero weights, one with weights summing to 0.5, a second valid-looking skeleton bound by mistake, and the
joint list reordered child-first (which poses exactly right, and is still rejected). `tests/test_skin_check.py` runs
the same controls on a glTF written straight from the reference, and faults in Godot's view, without Blender.

## Alpha cutoff

glTF's `MASK` keeps a texel when its alpha is at least `alphaCutoff`. A material's `alpha_compare` says which test
the source uses: **`GEQUAL`** (the default) keeps alpha at or above `alpha_cutoff`, `MASK`'s own rule, and
**`GREATER`** keeps alpha strictly above it. Both are exported exactly for 8-bit alpha, where byte `b` is alpha
`b / 255`. With `first`, the smallest byte that passes the test (`first / 255 >= alpha_cutoff` for `GEQUAL`,
`first / 255 > alpha_cutoff` for `GREATER`), the exported `alphaCutoff` is `(first - 0.5) / 255`, half a step below
`first`. Exactly the bytes `first` to 255 pass, whether a reader compares in float32 or in double.

The cutoff itself isn't exported, even for `GEQUAL`: Blender stores it as float32, the exporter writes that value,
and float32(`k / 255`) is slightly above `k / 255` for every byte `k` from 1 to 254. A reader comparing in double
would then drop byte `k` at a cutoff of exactly `k / 255`; a GPU, comparing in float32, would keep it.

Examples:
- **`GEQUAL`:** cutoff 0.5 keeps bytes 128 to 255 (`alphaCutoff` 0.5, which is 127.5 / 255); a byte-aligned cutoff
  `k / 255` keeps `k` to 255 (190 / 255 gives 0.74314..., 0.4 gives 0.39804...); cutoff 0.3337 keeps 86 to 255
  (0.33529...); cutoff 1.0 keeps 255 only (0.99804...); cutoff 0 keeps every byte, and `alphaCutoff` is 0 rather than
  half a step below it, since glTF requires `alphaCutoff` >= 0.
- **`GREATER`:** cutoff 0.5 keeps bytes 128 to 255 (`alphaCutoff` 0.5); cutoff 0.3337 keeps 86 to 255 (0.33529...);
  a byte-aligned cutoff `k / 255` keeps `k + 1` to 255; cutoff 0 keeps 1 to 255.
- **`GREATER` with cutoff 1.0** keeps nothing, since no alpha is above 1. The material's alpha becomes a constant 0,
  so Blender's preview shows nothing and the glTF has `alphaMode: MASK` with base colour alpha 0, which every reader
  drops, rather than a cutoff above 1 that a reader might clamp.

`mask_cutoff(compare, cutoff)` in `schema.py` computes this, and `extras.spindle_alpha` keeps the requested test and
cutoff for the port. Alpha that isn't 8-bit (a float texture, or a constant base colour alpha between two byte
values) can pass either test differently by up to half a step: with `GEQUAL` 0.4, alpha 0.399 passes.

## Extensions for real formats

These fields came from the first readers' needs. All are optional, and the defaults keep the behaviour described above. Where glTF has no field, the value goes to **extras**, which Godot keeps as metadata for the port's import step. The full syntax is in `schema.py`.

| Field | What the core does | In the glTF |
|---|---|---|
| material `textures` | One image node per slot. `base_color`, `normal`, `emission` and `metallic_roughness` are connected; `occlusion` and `other` are recorded only. | A texture per connected slot with its UV set (`texCoord`), wrap and filter. All slots, raw `source` values included, in `extras.spindle_textures` |
| slot `wrap_s`, `wrap_t` | `REPEAT`, `CLAMP` or `MIRROR`. Equal values use the image node's extension. Different values use the per-axis node chain the exporter recognises. | Sampler `wrapS` / `wrapT` |
| slot `filter` | `NEAREST` sets the node to Closest | `magFilter` 9728 |
| material `alpha_compare` | `GEQUAL` (the default) is glTF's own rule; `GREATER` keeps alpha above the cutoff. Both are exact for 8-bit alpha: see [Alpha cutoff](#alpha-cutoff). | `alphaCutoff` (or base colour alpha 0 when nothing passes), and the request in `extras.spindle_alpha` |
| material `depth_write`, `blend` | Kept as given, raw values included | `extras.spindle_depth_write`, `extras.spindle_blend` |
| mesh `color_space` | `sRGB` colours are converted to linear | `COLOR_0` (linear) |
| mesh `color_scale` | Kept | `extras.spindle_color_scale` on the mesh |
| mesh `exact: true` | Every face kept: a face repeating an earlier face's vertices gets its own vertex copies (appended, same values), so `mesh.validate()` doesn't merge it | Both faces drawn; `extras.spindle_exact_split` maps the added vertices to their source vertices |
| skin `normalize: false` | Raw weights (each 0 to 1) stay in the vertex groups | Normalised `WEIGHTS_0`, plus `extras.spindle_skin_weights: "raw"` on the mesh |
| `properties` on meshes and materials | Custom properties, like objects' | Mesh and material `extras` |
| object `colors` | Per-instance colours as RGBA8. `"extras"` (the default) keeps the mesh shared; `"copy"` gives the object its own mesh with the colours. | `"extras"`: the node's `extras.spindle_instance_colors` gives `file`, `offset` and `length` into `OUT.instance-colors.bin`, or `data` in base64 when exported inline. `"copy"`: a separate mesh with `COLOR_0` |
| object `camera` | A perspective camera with a vertical field of view and clip range. Only its placement is converted (its own frame is -Z forward in both conventions). | A camera, only when exported with cameras |
| animation `object` | Keys the object's whole transform, converted like its placement, on its own NLA track | An animation on that node |

**Export options:**
- `export_gltf(path, collection, instance_colors="sidecar" | "inline", export_cameras=False)`;
- on the CLI, `--instance-colors sidecar|inline` and `--cameras`.

Ports leave cameras out. Cinematic tools turn them on.

**A failed export changes nothing.** The sidecar is written first, under a temporary name, before any object is
touched, so a missing folder or a full disk stops the export with the scene as it was. Each object's colour array
is swapped for its reference only around the exporter's call, and every swapped property, the active collection
and the scene's `fps_base` (see Clip timing) are put back on every way out. The sidecar takes its own name only after the export succeeded, so a
failed export leaves an earlier sidecar alone, and a retry under another name writes and refers to its own.

**Provenance:** keep source offsets and ids that write-back needs in `properties`. They survive the build, a `.blend` save and reload, and export, and the round-trip test checks all three.

## The Godot export settings

`export.GODOT_DEFAULTS`, with the reason for each:
- **GLB, Y-up:** glTF and Godot are both Y-up, and one file is simplest.
- **No tangents:** Godot generates them on import.
- **Armature modifiers not applied,** so skins stay skins.
- **Animation mode ACTIONS, not sampled:** each animation exports as its own glTF animation, with its keys at their
  exact times (see [Clip timing](#clip-timing)).
- **Active colour attribute as COLOR_0:** vertex colours come through.
- **Extras on:** custom properties become node metadata in Godot.
- **No cameras or lights:** a port adds its own.

To change any of them, pass keyword overrides to `export_gltf()`.

## Tests

```sh
nix develop ./nix -c tests/run.sh       # the pure-Python tests, then every tests/blender_*.py suite
nix flake check ./nix                   # the same, in the Nix sandbox: one check per suite
python3 tests/run.py --blender PATH     # the same without Nix (Python 3, Node.js 18+, any Blender 4.2+)
```

Every headless Blender suite is a file `tests/blender_<name>.py`, run by `tests/run.sh` and, as the check `<name>`,
by `nix flake check` (`roundtrip`, `tools`, `rc`, ...). A title's new suite is picked up by both without editing
`nix/`.

**glTF validation.** Each suite's flake check runs the Khronos glTF validator (`tests/gltf_validate.js`, pinned in
`nix/flake.nix`) over every `.glb` and `.gltf` the suite exported, and any error fails the check. `tests/run.sh`
does the same inside the nix shell, and `tests/run.py` everywhere else, with the same validator package downloaded
by its pinned hash (`tests/test_run.py` keeps the runner, its suites and that pin in step with the flake). Inputs
that are broken on purpose live in a `refusals/` folder, which is skipped. The one warning the exports give,
`NODE_SKINNED_MESH_NON_ROOT`, is how Blender's exporter places a skinned mesh under its armature node. The glTF spec
allows it, because a skinned mesh ignores its parent's transform.

**The scene.** `tests/fixture.py` writes a synthetic Y-up scene:
- three instanced crates with a generated checker texture, plus red and cut-out materials;
- a skinned column on a three-bone chain;
- two animations.

**The round trip.** `tests/blender_roundtrip.py`:
- builds the scene and checks it, including:
  - shared mesh data;
  - per-face materials;
  - the axis conversion;
  - bones;
  - skin groups;
  - the NLA tracks;
- exports the GLB, reads its JSON and checks it, including:
  - instancing;
  - the skin, bound to the column's node, with `JOINTS_0` and `WEIGHTS_0` on its primitive;
  - the two animations;
  - the materials, alpha mask and double-sided flag;
  - extras;
  - the Y-up translation;
- re-imports the GLB;
- refuses the scene without the column's armature, building nothing;
- registers and unregisters the add-on.

It makes 122 checks in all, covering every extension above.

**Clip timing.** `tests/blender_timing.py` builds clips at 30, 60, 15 and 25 fps, a camera clip and the three
interior-peak clips (25, 24 and 30000/1001 fps) in one scene, once at 24 fps and once at 30 / 1.001 fps. It checks
each clip's first and last glTF times, its duration, intermediate keys and their values, all 61 keys of a 60 fps
clip, and the rest channels. Then it writes each export's timing evidence and runs the evidence check over all eight
clips (see [Clip timing](#clip-timing)). Four must-fail controls are each refused by their own guard, with the later
stages not evaluated: the scene exported with the 25 fps peak flattened in the source (peak), a key moved off its
25 fps grid and two keys swapped out of order in the exported bytes (timestamps), and the good export's evidence
checked against the flattened export (digest). The tampered bytes stay in memory. `tests/test_timing_check.py` runs
the same check without Blender, on a GLB written straight from the source: the fixture's times by hand, a 30 Hz bake
of the pulse missing its peak, the same controls, a peak 0.01 low, a report with a wrong time or an NTSC rate rounded
to 30, and a missing clip. `tests/blender_rc.py` checks that the R&C walk cycle's two keys at 15 fps are 1/15 s
apart.

**The installed add-on.** `tests/blender_addon.py` builds the extension zip, installs it into a throwaway Blender
profile and, in a second Blender, imports synthetic files through the installed *Game file* operator: every R&C
reader with its game profile, and both Killzone 3 input forms (a loose core with the RTTI schema, an archive with its
entry). Without a required option, with an unknown one or with a value outside the choices, the operator must refuse
with a message naming the option and build nothing. It also checks the dialog's rows and the problems it lists, and
that the CLI answers the same mistakes, and a malformed input, with exit 2 and no traceback, and an output it can't
write (the colour sidecar, the `--record` file, a read-only folder) with exit 1 in one line. Scenes naming a missing
texture (as a base colour and in a named slot), a folder or a file that can't be read exit with 2 in one line naming
the file and the slot, with no `.glb`; so does a stand-in reader's scene with a missing texture, and a texture that
disappears after the check (the check skipped) exits with 1 in one line. `tests/test_core.py` checks
`check_textures` without Blender: the fixture's files, a missing file, an absolute path, an unused texture, many
users shortened, a folder, a broken link, a FIFO (refused without being opened) and a file without read permission.
