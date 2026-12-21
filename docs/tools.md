# Tools

The game-agnostic helpers that sit beside the core. They were adapted from rc-blender and rewritten against
`spindle/core/`, with nothing title-specific left in them. Per-title data (which bones are a head, which record a
placement lives in) comes from the readers.

| Module | What it does | Needs Blender |
|---|---|---|
| `winding.py` | `orient(positions, faces, normals)` makes face winding consistent per island, choosing each island's facing by a vertex-normal vote. `edge_conflicts(faces)` counts edges whose two faces disagree | no |
| `placement.py` | Patches 4x4 float placement records in place: `f32`, `patch_position`, `patch_basis`, and `basis_editor` for writing an edited Blender object back while keeping source shear | only `basis_editor` |
| `readback.py` | `verify(scene)` runs the read-back checks on a built or reopened scene. Also runs as a script on a `.blend` | yes |
| `rig.py` | `organize_controls(armature, groups)` puts named bone subtrees into bone collections (for example Jaw, then Head) | yes |
| `sidebar.py` | The *View3D › Sidebar › Spindle* panel, with `spindle.change_scene` and `spindle.select_controls` | yes |
| `batch.py` | Runs many reads or scene builds, one fresh Blender process each, with a read-back of each saved `.blend` | no (it starts Blender) |
| `combine.py` | Combines finished OBJ, GLB and glTF exports into one new `.blend`, a collection per source, textures packed | yes |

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
- non-finite values and singular bases are refused, and the record is left unchanged.

**`basis_editor(y_up, key="source_matrix")`** expects the source matrix in `obj[key]` as 16 floats, columns
first. Readers store it there, in the object's `properties`.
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

**Animated objects:** finite transforms, bone poses and deformed vertices at the first, middle and last frame.

The script prints each problem and exits 1 if there are any.

## Control groups

```python
rig.organize_controls(armature, [("Jaw", "jaw_root", 4), ("Head", "head_root", None)])
```

The list is processed in order. Each group takes its root and all descendants, minus bones already claimed, so
list an inner group before the group that contains it. If a root is missing or an expected count doesn't match,
the function returns False and changes nothing.

## Batch runs

```sh
python3 spindle/core/batch.py jobs.json [--blender PATH] [--skip-existing]
```

`jobs.json` is a list of `{"reader": id or null, "input", "output", "blend"?, "options"?}`.

**Fresh process per job.** Each job runs in its own Blender process. A job with a `blend` path is then checked by
`readback.py` in a second process.

**Existing outputs** are an error, unless `--skip-existing` is given. That option leaves them untouched and
unverified.

**A missing output** after a successful run is an error.

## Tests

`tests/test_tools.py` covers winding, placement and the batch runner in plain Python.

`tests/blender_tools.py` builds the synthetic fixture and checks:
- read-back problems are found: a bad material index, a NaN vertex, a stray vertex group;
- the control groups;
- the sidebar operators;
- the placement editor, on a sheared record.

Both run from `tests/run.sh` and `nix flake check ./nix`.
