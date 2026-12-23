# Killzone 3 readers

`spindle/formats/kz3/` reads Killzone 3 data from the player's own copy. It holds no keys and has no decryption code:
it reads the game's `data_ps3.psarc` as it is on the disc (or `.core` files extracted from it). It never writes into
the input's folder.

| Module | What it does |
|---|---|
| `__init__.py` | Registers `kz3.level`; options and the input forms |
| `rttibin.py` | Decoder for `.core` files (`RTTIBin<1.73>`), driven by the RTTI schema; strict |
| `sources.py` | The two input forms: the PSARC archive (zlib, read-only) and extracted `.core` files |
| `geometry.py` | Vertex arrays (inline and streamed) and index arrays |
| `textures.py` | Texture payloads (DXT1/3/5, inline or streamed top level) and the DDS files Blender loads |
| `level.py` | Placed static meshes, LOD and multi-meshes, materials and textures into the neutral scene |

## `kz3.level`

```sh
# from the game's archive
blender -b --factory-startup --python-exit-code 1 -P spindle/core/cli.py -- read kz3.level \
  .../PS3_GAME/USRDIR/data_ps3.psarc OUT.glb \
  --option rtti=RTTI.json \
  --option entry=LocalCachePS3/lumps/levels.single_player.<level>.<section>.<lump>.core \
  --option shared="LocalCachePS3/lumps/levels.single_player.<level>.section_shared.<lump>.core" \
  --option textures=OUT_TEXTURES

# from extracted files (each core's .corestream must sit next to it)
blender ... -- read kz3.level LEVEL.core OUT.glb --option rtti=RTTI.json --option shared="A.core;B.core" \
  --option textures=OUT_TEXTURES
```

| Option | Meaning |
|---|---|
| `rtti` | The RTTI schema (JSON) dumped from the player's own executable. Required; the environment variable `SPINDLE_KZ3_RTTI` also works. |
| `entry` | With a `.psarc` input: the level core's path in the archive (case-insensitive; a unique tail such as `lumps/x.core` is enough). |
| `shared` | Cores whose objects the level references by id (shared textures and meshes), separated by `;`. Archive paths for an archive input, file paths otherwise. |
| `textures` | Folder for the decoded textures (DDS). It must be outside the input's folder, and several levels may share it (see "Texture files" below). Without it, materials list their samplers but get no images. |
| `occluders` | `1` keeps depth-only (occluder) primitives. Default `0`. |

**In Blender,** *File › Import › Game file*, with the reader `Killzone 3 level core`, shows the same options in its
side panel: *RTTI schema* and *Texture folder* as path fields, *Archive entry* and *Shared cores* as text. *Archive
entry* is marked required when the selected file is a `.psarc`. The panel lists a missing RTTI schema or entry
before Import runs; with `SPINDLE_KZ3_RTTI` set, the schema is not missing.

**The RTTI schema.** Every `.core` object is a reflected class. Its members come from the RTTI the game's executable
carries, so the reader needs that schema. It is the same JSON the Killzone 3 port's tools use (`{"classes": [...],
"types": {...}}`), dumped from the player's own decrypted executable. It is game-derived data, so it is never in
this repository. Making it is a step of each port's local build.

**Output.**
- Units: Z up, metres (`units: {"up": "Z", "scale": 1.0}`).
- One root object named after the core. Its properties hold every count: what was placed, and what was left out and
  why (see "Fail-closed" below).
- One object per `StaticMeshInstance`, placed by its matrix, with `kz3_object`, `kz3_resource`, `kz3_class` and
  `kz3_name` properties for write-back.
- `LodMeshResource`: its first level. `MultiMeshResource`: an empty with one child per part.
- One scene mesh per mesh resource, so instances share it (in Blender and in the glTF).
- Meshes have positions, normals, vertex colours and UV sets:
  - layer 0 is the diffuse set;
  - layer 1 is the lightmap set, when the vertex array has one (Godot imports it as UV2).
- One material per render effect, from its first technique:
  - cull mode, blend mode, alpha test and depth write;
  - every texture binding as a texture slot with its sampler name and raw values in `source`;
  - the raw render-pass values in the material's properties.

**Texture files.** Each texture is written once, named after the level (the main core's name without `.core`)
and the core that holds it:
- `kz3_<level>_<index>.dds` for a texture of the level's own core;
- `kz3_<level>__<shared core>_<index>.dds` for one from a shared core;
- `_data` before `.dds` for a texture used as non-colour data.

Names are made file-safe (lower case, other characters as `_`). So several levels share one folder without
touching each other's files. A file that already holds the same bytes is reused, so reading a level again into
the same folder is fine. A file with other bytes stops the read with exit code 2 and is left as it is: an
unrelated file, a texture edited since, or a different level of the same name. Move it away or choose another
folder.

## Format notes

Byte layouts are in the module docstrings. Evidence came from the Pyrrhus beach cores (decoded with the frozen port's
tools, read-only; only counts are kept here).

| Point | Evidence |
|---|---|
| Vertex semantics: 0 position, 4 tangent, 5 binormal, 6 normal, 7 colour (u8 x 4), 8 UVs (f16 x 2 or x 4) | Semantic 6 agrees with the face normal in 46,799 of 49,204 sampled triangles (179 opposite, the rest near zero); 4 and 5 are near perpendicular to it. KZ2's notes give the same codes. |
| Storage: 1 s16 normalised, 2 f32, 3 f16, 4 u8 normalised, 6 packed 11:11:10 | Positions use 1, 2, 3 and 6; normals, tangents and binormals 6. |
| Positions are mesh-local: `LocalTranslateScale.xyz + p * LocalTranslateScale.w` | All storages; the reader checks every vertex against the mesh's bounding box. |
| Four-component UVs are (lightmap, diffuse) | First pair: 0.001 to 0.999 on every array checked; second pair tiles (-30 to 77). 417 of 454 opaque effects bind `inSampler_LM`. |
| A primitive draws `indices[StartIndex:EndIndex]` with `IndexOffset` added | 709 index arrays are tiled exactly by their primitives' ranges; 38 are shared by several primitives with different offsets. |
| Streamed vertex arrays: the header is followed by one u32, the offset of the data in the `.corestream` | 94 of 204 arrays in one core. They start right after the streamed texture levels. |
| Texture header and streamed top levels | Every texture's chain size matches its mip sizes. |
| Index topology 0x81 (flag 0x80) is read like 1 (ASSUMPTION) | Same payload size; faces agree with vertex normals at the same rate (94 % against 91 %). Counted on the root object. |
| Real data | 102 section cores read and validate (one also through Blender); counts are kept in the port's own notes, not here. |

**ASSUMPTIONs** (marked in the code too):
- Two-component UVs are stored with v down, so the reader flips them. Four-component UVs are stored with v up and
  are kept. This is the rule of the Hammer proof of concept, which renders textured but has had no fidelity check.
- `inSampler0` is the base colour. The other samplers are recorded as `other` slots until their roles are known.
  `inSampler_LM` reads UV layer 1.
- `LodMeshResource.Meshes[0]` is the most detailed level.
- Vertex colours are RGBA in that byte order, and linear.

## Fail-closed

The reader never guesses.
- A payload that disagrees with its own header raises `FormatError`. So do a stored object length that does not
  match, bytes left over, or an index outside its array. The CLI reports it in one line and exits with 2.
- So do an archive whose sizes run past its end, a compressed archive block that doesn't unpack to its exact length, and
  an RTTI schema of the wrong shape, without a member the level needs or with a member of a type the reader can't use.
  Only the classes and types a level uses are checked. A block stored uncompressed carries no checksum, so damage
  inside one can't be seen here.
- A missing `rtti` (and no `SPINDLE_KZ3_RTTI`), a `.psarc` input without `entry`, an unknown option or an
  `occluders` value other than `0` or `1` is refused before anything is read, with exit 2.
- Anything not read yet is left out and counted on the root object. That covers skinned meshes, texture formats
  other than DXT, cube maps, unresolved external references, occluders and primitives whose vertices fall outside
  their bounding box. The counts are named `kz3_<what>`.

Not read yet:
- skinned and blended meshes;
- entity placeholders (`EntityPlaceHolder` and the models they spawn);
- particle systems;
- decals;
- lights;
- non-DXT textures, whose layout on the RSX is unverified.

## Tests

```sh
nix develop ./nix -c tests/run.sh       # includes tests/test_kz3.py and tests/kz3_cli.sh
```

- `tests/kz3_fixture.py` writes synthetic files:
  - a tiny RTTI schema;
  - a level core and its `.corestream`;
  - a shared core;
  - a PSARC archive holding all three.
- The level covers instancing, LOD, multi-mesh parts and both vertex-array forms. It also has inline and streamed
  textures, an external reference, an occluder, a degenerate triangle and a reference that does not resolve.
- `tests/test_kz3.py` checks:
  - the scene;
  - every planted fault: bad magic, truncation, trailing bytes, a wrong stored length, a class missing from the
    schema, a missing schema, a textures folder inside the input, an encrypted archive, a missing `.corestream`,
    payload extents, unknown storage, index topology, texture sizes, zero-scale transforms and a primitive outside
    its bounds;
  - the textures folder: an unrelated file and an edited texture where a texture goes are refused and left as
    they are, a second read reuses identical files, two levels share one folder without touching each other's
    files, and a different level of the same name is refused.
- `tests/kz3_cli.sh` runs the real CLI in Blender on the files and on the archive, checks both GLBs
  (`tests/check_kz3_glb.py`) and checks that a read without the schema, with a
  damaged one, and a damaged scene file each exit with 2.
- `tests/blender_addon.py` imports both input forms through the installed add-on's *Game file* operator, and checks
  that a loose core without `rtti`, an archive without `entry` and a bad `occluders` value are refused by name.
