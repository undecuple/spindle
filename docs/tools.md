# Tools

The game-agnostic helpers that sit beside the core. They were adapted from rc-blender and rewritten against
`spindle/core/`, with nothing title-specific left in them. Per-title data (which bones are a head, which record a
placement lives in) comes from the readers.

| Module | What it does | Needs Blender |
|---|---|---|
| `winding.py` | `orient(positions, faces, normals)` makes face winding consistent per island, choosing each island's facing by a vertex-normal vote. `edge_conflicts(faces)` counts edges whose two faces disagree | no |
| `placement.py` | Patches 4x4 float placement records in place: `f32`, `patch_position`, `patch_basis`, `source_matrix` (decodes and checks a stored source matrix), and `basis_editor` for writing an edited Blender object back while keeping source shear | only `basis_editor` |
| `readback.py` | `verify(scene)` runs the read-back checks on a built or reopened scene. Also runs as a script on a `.blend` | yes |
| `rig.py` | `organize_controls(armature, groups)` puts named bone subtrees into bone collections (for example Jaw, then Head); `select_pose_bone` and `pose_bone_selected` set and read a bone's Pose Mode selection | yes |
| `sidebar.py` | The *View3D › Sidebar › Spindle* panel, with `spindle.change_scene` and `spindle.select_controls` | yes |
| `batch.py` | Runs many reads or scene builds, one fresh Blender process each, with a read-back of each saved `.blend` | no (it starts Blender) |
| `cache.py` | The batch runner's conversion cache: a job whose inputs, options and tool version are unchanged is not converted again | no |
| `combine.py` | Combines finished OBJ, GLB and glTF exports into one new `.blend`, a collection per source, textures packed | yes |
| `compare.py` | Reports what changed between two conversion outputs of the same assets: added and removed assets, and per changed asset its meshes, materials, textures, skins and skeletons, animations and nodes | no |

## Winding

`orient()` re-winds geometry. Use it only where a format's winding is known to be unreliable, and keep it off in
fidelity paths that must reproduce the source exactly.

How it works:
- Polygon order and vertex indices stay stable, so material slots and other per-face data keep lining up.
- Faces that share a manifold edge get consistent winding.
- Each connected island then faces the way its source vertex normals vote.
- An island with no normals, or only zero normals, keeps its first face's winding.

## Placement records

**Layout.** The defaults match a big-endian record:
- three basis columns of 16 bytes at +0, +16 and +32, each holding x, y and z plus a fourth lane;
- the position at +48.

`stride`, `position_offset` and `endian` cover other layouts.

**Writes are minimal:**
- an axis whose stored value already rounds to the same float isn't written, which keeps signed zeros;
- fourth lanes are never touched;
- non-finite values and singular bases are refused, and the record is left unchanged. `patch_position` checks all
  three axes before writing any, so a bad Y or Z doesn't leave a new X behind. A stored axis that isn't finite is
  simply replaced.

**`source_matrix(raw)`** decodes a stored source matrix into 16 floats: the readers' space-separated text (properties
hold no lists) or a sequence of 16 numbers. It raises `ValueError`, naming the problem, for another count, an entry
that isn't a number, or a non-finite value in the transform (the basis columns' x, y and z, and the position). The
fourth lanes only need to be numbers, NaN included: a format may keep unrelated data there, such as the u32 in an
R&C Shrub's +0x3C.

**`basis_editor(y_up, key="source_matrix")`** expects the source matrix in `obj[key]`, columns first, in either form
`source_matrix` accepts. Readers store it there, in the object's `properties`.
- It decodes and checks the matrix with `source_matrix` before building or writing anything: a missing or bad
  matrix raises `ValueError` and the record is left unchanged.
- It reproduces Blender's import decomposition, so an untouched object writes nothing.
- An edited object's world-space change is applied to the original basis, so shear that Blender's location,
  rotation and scale can't hold survives.

## Combining exports

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P spindle/core/combine.py -- \
    OUT.blend level.glb props.gltf floor.obj
```

Each source goes into its own collection, named after the file, and every texture is packed. It's for gathering
converted scenes to inspect, or handing a level and its props to an artist as one file.

The run refuses, and leaves no output, when:
- the output already exists or isn't a `.blend`;
- a source isn't OBJ, GLB or glTF;
- a glTF holds more than one scene;
- an OBJ's material library is missing;
- a source imports no polygon mesh;
- a texture can't be packed.

It runs in its own background Blender process, since it starts from empty factory settings.

## Read-back checks

```sh
blender -b --factory-startup --python-exit-code 1 -P spindle/core/readback.py -- FILE.blend [--packed]
```

**Images:** each one loaded with a non-zero size, and packed into the file with `--packed`.

**Meshes:**
- polygons present;
- material indices within the slots;
- finite vertex positions.

**Skinned meshes:**
- every vertex group names a bone;
- weights sum to 1, except on meshes flagged `spindle_skin_weights: "raw"` (skin `normalize: false`), where each weight must be 0 to 1;
- moving the strongest bone of vertex 0 deforms the mesh, and restoring the bone restores it.

**Animated objects:** each clip is played on its own: the active action and every NLA strip's action, each with its
slot. The builder leaves every clip on a muted NLA track with no active action, so the scene as saved plays none of
them. At every key frame of the clip and at its first, middle and last frame, these must hold:
- the transform is finite and within 100,000 units of the origin;
- the bone poses are finite;
- the vertices of meshes skinned to the rig deform to finite points.

A problem names the clip and the frame, for example `animation mover: clip long: broken transform at frame 13`.
Afterwards the active action and slot, the NLA settings and mute flags, every value the clips animate and the scene
frame are as they were, also when a check raises. An object in NLA tweak mode is checked as it stands, at its tweaked
clip's frames. `tests/blender_readback.py` (flake check `readback`) covers this on synthetic clips.

The script prints each problem and exits 1 if there are any.

## Control groups

```python
rig.organize_controls(armature, [("Jaw", "jaw_root", 4), ("Head", "head_root", None)])
```

The list is processed in order. Each group takes its root and all descendants, minus bones already claimed, so
list an inner group before the group that contains it. If a root is missing or an expected count doesn't match,
the function returns False and changes nothing.

`rig.select_pose_bone(pose_bone, selected)` and `rig.pose_bone_selected(pose_bone)` work on every supported Blender:
Blender 5 keeps Pose Mode selection on the pose bone (`PoseBone.select`), Blender 4 on the armature bone
(`Bone.select`). They check which attribute exists instead of comparing versions; `spindle.select_controls` uses them.

## Batch runs

```sh
python3 spindle/core/batch.py jobs.json [--blender PATH] [--skip-existing] [--cache DIR | --no-cache] [--rebuild]
```

`jobs.json` is a list of `{"reader": id or null, "input", "output", "blend"?, "options"?}`.

**Fresh process per job.** Each job runs in its own Blender process. A job with a `blend` path is then checked by
`readback.py` in a second process.

**Existing outputs** are an error, unless `--skip-existing` is given. That option leaves them untouched and
unverified. Every place the job writes counts: the `.glb`, its instance-colour sidecar (`OUT.instance-colors.bin`)
and the `.blend`. Readers never replace a texture file either: one already in place with the same bytes is reused,
and one with other bytes stops the job.

**A missing output** after a successful run is an error, and so is a `.glb` whose nodes name an instance-colour
sidecar that wasn't written.

**Nothing is published until the job has passed.** The build writes the `.glb`, its sidecar and the `.blend` into
a staging folder beside each destination (`.spindle-staging-<id>/`), and the read-back checks the staged `.blend`.
Only when both succeed are the staged files moved onto their destinations. A failed job, whether a bad input, a
failed build or a failed read-back, leaves the earlier outputs exactly as they were and removes its staging
folders and any texture files the failed reader created (cli.py's `--record` lists them even after a failure).

## Change reports

```sh
python3 spindle/core/compare.py BEFORE AFTER [--json] [--exit-zero] [--ignore PATTERN ...]
```

Compares two output folders (or two files) of the same asset set, for example the exports before and after a
reader or export change. Assets are matched by their path in the folder; parts inside an asset by name.

**What it looks at, per kind of file:**
- **glTF** (`.glb`, or `.gltf` with its buffers and images):
  - meshes: primitives, vertex and index counts, a geometry hash over positions and index values, an attribute
    hash over the other vertex data, morph targets, the materials used;
  - materials: colour, metallic, roughness, emissive, alpha mode and cutoff, double-sided, each texture slot's
    image, UV set and sampler, and extras such as `spindle_blend`;
  - images: format, size and content hash;
  - skins: joint count, joint names and bind matrices;
  - animations: channels, keyframes, duration and a data hash;
  - nodes: mesh, skin, transform and extras.
- **Neutral scene files** (`.json`, schema `spindle/scene`): meshes, materials, textures, skeletons (bone count,
  names, hierarchy, rest matrices), animations (target, fps, tracks, keyframes, duration) and objects.
- **Textures** (`.dds`, `.png`, `.jpg`): format, size, mip count and a pixel hash.
- **Anything else**, such as instance-colour sidecars and `.blend` files: size and content hash. A `.blend` saved
  twice is rarely byte-identical, so `--ignore '*.blend'` is usually wanted.

**What counts as a change.** Index values are compared, not how they are stored. When an asset's bytes differ but
none of its parts do, it is still listed, with its whole-content hash. A glTF that differs only in its `asset`
block (the exporter's version string) counts as unchanged. A file that can't be read is reported as
`unreadable`, with the reason, rather than stopping the run. Hashes are the first 16 hex digits of SHA-256.

**Output.** A text report, one line per added, removed or changed asset, then one line per changed part:

```text
changed  level.glb (gltf)
  mesh 'crate': geometry 41c2... -> 9a07...; indices 36 -> 42; vertices 24 -> 28
  material 'metal': roughness 0.5 -> 0.25
summary: 0 added, 0 removed, 1 changed, 12 unchanged
```

`--json` prints the same report as JSON (`"schema": "spindle/asset-changes"`, `"version": 1`): `added`, `removed`,
`changed` (each with its `parts` and their `before` and `after` values), `unchanged` and `differences`.

**Exit codes:** 0 nothing differs, or `--exit-zero`; 1 something differs; 2 bad arguments or a missing folder.

## The conversion cache

Batch runs keep a cache of what they converted, so a rerun converts only what changed. It is on by default, in
the user's cache folder (`$XDG_CACHE_HOME/spindle/conversions`, `~/Library/Caches/spindle/conversions` or
`%LOCALAPPDATA%\spindle\conversions`); `--cache DIR` chooses another folder.

**The key.** Each job gets a SHA-256 key over:
- **the tool version:** Spindle's version, a hash of the sources that run the job (`spindle/core/` plus the
  reader's own title package, so a change in one title's reader leaves the other titles' entries alone) and the
  Blender version and build hash;
- **what the job does:** the reader id (or a scene build), its options, and the output's and `.blend`'s file names
  (an export names its sidecar inside the glTF). With a `.blend`, also the input's absolute path, since a `.blend`
  records absolute texture paths;
- **the source's identity,** as the reader declares it (`Reader.inputs`, see [core.md](core.md#adding-a-reader-formatstitle)):
  for example a KZ3 level core's name, which names the scene's root. The same bytes under another name are
  converted again. A reader that declares nothing, and a scene build, are known by the input's file name;
- **the content of every input:**
  - every file the reader declares it may open, each by its path relative to the input's folder, with a missing
    one recorded as missing: an R&C later level cache with `level_textures.psarc` and `level_uncached.psarc`
    beside it, an HD level's `engine.ps3` with every file of its `levelN` folder (`vram.ps3`, Moby packs, terrain
    chunks), a KZ3 core with its `.corestream` and each shared core with its own;
  - for a reader that declares nothing, and a scene build: the input file and its companions, the files in its
    folder with the same stem, or every file under an input folder;
  - every option value that names an existing file, with its companions (a `;` list is split);
  - for a scene build, the scene's texture files;
- **every `SPINDLE_*` environment variable**, and the content of any file one names;
- **the key's own version** (now 2). A change to what goes into keys raises it, so entries made by an earlier
  Spindle are never matched again: their jobs are converted once more, and the old entries simply go unused.

A file the reader opens that none of these name is outside the key. Such a reader should declare it in `inputs`.

**What an entry holds.** Copies of the job's outputs, each with its SHA-256:
- the `.glb`, its instance-colour sidecar and the `.blend`;
- for a reader job, the texture files the reader used (outside the input's folder): role `texture` for a file it
  created, `shared texture` for one it found already in place with the same bytes and only reused.
  `cli.py --record FILE` lists them, and which ones the reader created, for the runner.

**A hit** puts any missing or different output back from the entry, or does nothing when everything is already in
place. The read-back step is not repeated: the entry was checked when it was made.

**Damaged entries.** Every copy is checked against its hash before use. An entry with an unreadable `entry.json`,
or a copy that is missing or doesn't match, is removed and the job is converted again.

**Safe replacement.** `outputs.json` in the cache folder records every file the cache put in place, and its hash.
- A file is recorded only when Spindle actually wrote it there: a build created or replaced it, or a hit copied
  it from an entry. A file that was already in place with the right bytes, such as a copy made by hand or a
  texture another job wrote, is never recorded, so it never becomes the cache's to replace or remove.
- When a job's inputs change, it is converted again into staging (see Batch runs) while its earlier outputs stay
  in place; the texture files the cache wrote for it are set aside (renamed to `.spindle-old-<id>-NAME`), so the
  reader can write them again. Only when the new set has passed does it replace the earlier one, and the set-aside
  textures are removed. If the job fails, the set-aside textures come back and the earlier set is untouched; the
  earlier entry is still in the cache, so putting the input back restores the set without converting.
- Only files the cache wrote, and unchanged since, are ever replaced or removed.
- Any other file where an output goes stops the run, as without the cache. `--skip-existing` skips that job
  instead.

**Switches:**
- `--rebuild` converts every job again and refreshes its entry;
- `--no-cache` runs as before, without the cache.

The run ends with one line of statistics:

```text
cache: 3 jobs: 2 hits (1 up to date, 1 restored), 1 misses, 0 damaged entries redone, 1 stored
```

The cache folder may be deleted at any time. Run one batch per cache folder at a time.

## Tests

`tests/test_tools.py` covers winding, placement and the batch runner in plain Python. For placement that includes
a refused position leaving the record byte for byte, and `source_matrix` on the R&C HD reader's own output and on
bad input (wrong count, non-numbers, NaN or infinity in the transform). `tests/test_compare.py`
covers the change report on synthetic glTF, `.gltf`, scene, DDS, PNG and sidecar files it writes itself.
`tests/test_cache.py` covers the conversion cache with a stand-in for Blender:
- a second run converts nothing;
- a changed input, companion, option file or `SPINDLE_*` variable converts only the jobs it feeds;
- a changed option or tool version invalidates;
- damaged entries are found and redone;
- deleted outputs and textures come back;
- files the cache didn't write are never replaced;
- a copy made by hand where a hit's output goes stays unowned, across a later change of the input;
- a texture one job wrote and another reused stays the first job's, and the entries tell the two apart;
- without the cache, an existing instance-colour sidecar stops the job;
- the readers' declared inputs: an R&C later level's companion archive added, changed or removed, a changed
  `vram.ps3` beside an HD `engine.ps3`, a renamed KZ3 core (with matching companions) and a `.corestream` that
  appears each change the key; with a stand-in reader, a cached result matches a fresh conversion after a
  companion is added, edited or deleted and after the source is renamed;
- a failed rebuild (bad input, or a failed read-back) leaves every earlier output and texture byte for byte, with
  no staging folder or set-aside file left; without the cache, a failed job publishes nothing.

`tests/blender_cache.py` runs the same cycle with real builds: convert, up to date, restore a deleted `.glb`,
convert again after a texture change, a failed rebuild from a scene replaced by `{}` that leaves the `.glb`, its
sidecar and the `.blend` byte for byte, two KZ3 jobs where the second only reuses the first one's textures, a KZ3
core copied under another name (converted again, its root named after it), and an HD level whose `vram.ps3`
changed (converted again, its textures equal to a fresh conversion's).

`tests/blender_tools.py` builds the synthetic fixture and checks:
- read-back problems are found: a bad material index, a NaN vertex, a stray vertex group;
- the control groups;
- the sidebar operators;
- the placement editor, on a sheared record and on the R&C HD reader's own output: untouched objects write nothing,
  an edit writes only the basis and reads back through the reader as edited, and a bad or missing matrix is
  refused with the record unchanged;
- the change report on real exports: two exports of the same scene match, and a material edit is reported as
  that material's roughness and nothing else.

All run from `tests/run.sh` and `nix flake check ./nix`.
