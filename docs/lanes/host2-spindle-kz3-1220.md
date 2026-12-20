# Lane report: host2/spindle-kz3-1220 (Killzone 3 reader)

Last updated 2026-12-20 17:59 CST by the host2 lane (lane2), independent review.

**Branch:** `host2/spindle-kz3-1220`, from `main` 2f8f13b (which already has the texture-slot schema).
**Goal:** a registered `kz3.level` reader built from the Hammer proof of concept's decoders:
- core resources, meshes, vertex streams and textures;
- strict and fail-closed;
- synthetic fixtures and headless Blender tests;
- a real-data smoke run recorded as counts only.

## Status

| Item | State |
|---|---|
| `spindle/formats/kz3/` with `register_readers` and `kz3.level` | done |
| Meshes with UV sets, colours and normals; instancing; LOD and multi-mesh; materials with per-sampler texture slots | done |
| Synthetic fixtures; pure tests; headless CLI test in Blender | done (see Tests) |
| Real-data smoke run (counts only) | done: one core through Blender, 102 cores without Blender (see Log) |
| User doc: `docs/formats-kz3.md` | done |

## Log

- 2026-12-20 17:10: first commit of the reader.
  - Sources:
    - the frozen KZ3 port's `.core` decoder (adapted, made strict);
    - kz3-godot `tools/hammer.py` (vertex, texture and LOD rules);
    - KZ2's round-24 notes (vertex semantics and storage codes agree).
  - Census of two Pyrrhus beach cores, read-only and in a temporary folder. It settled:
    - the vertex semantics (normal = 6, checked against face normals);
    - the UV pair order;
    - per-primitive index ranges;
    - streamed vertex arrays.
  - The figures are in `docs/formats-kz3.md`.
  - One correction to the proof of concept: `hammer.py` draws the whole index array for every primitive. Here each
    primitive draws only `[StartIndex, EndIndex)`. The two agree when one primitive covers the whole array, which
    is the common case: 709 of 749 arrays.
- 2026-12-20 17:15-17:54: real-data smoke runs. Read-only from the game's archive; outputs only under the ignored `local/`
  folder; nothing from them is committed. Counts only:
  - **Blender, one core** (the Pyrrhus beach lump `assets_optimized_beachgpst_highwayartendbeach`, with the level's
    `section_shared` baselumps core as `shared`). `kz3.level` through the CLI, exit 0, 12 s wall, 1.4 GB peak RSS.
    - Instances: 85 in the core, 83 placed. The other 2 reference meshes whose primitives all fall outside their
      bounding box (4 primitives).
    - Meshes and triangles: 165 meshes and 91,967 triangles, 369 primitives read, 95 occluder primitives left out.
    - Textures: 138 written; 2 RGBA_8888 and 1 RGBA_FLOAT_16 not read.
    - External references not resolved: 0.
    - GLB: 809 nodes, 767 with a mesh, 165 glTF meshes (81 used more than once, up to 53 times), 282,139 placed
      triangles.
    - Attributes on 369 primitives: NORMAL 369, TEXCOORD_0 361, TEXCOORD_1 350, COLOR_0 155.
    - Materials: 118, 116 with a base colour texture; 50 images.
  - **Cross-check with `hammer.py` on the same core:** 279,191 placed triangles. This reader places 282,139, and
    the difference is fully accounted for:
    - 572 come from translucent surfaces, which `hammer.py` drops and this reader keeps;
    - 2,376 come from the bounding-box tolerance. With `hammer.py`'s fixed 0.02, this reader also gives 279,191
      (verified by running it that way). It allows 0.02 plus 0.01 % of the box's extent, because large quantised
      meshes overshoot their boxes by a few centimetres.
  - **No Blender, 102 cores:** every section core of Pyrrhus Outskirts plus 40 random section cores of other levels
    (seed 1220), each with its level's `section_shared` cores.
    - First run: 95 read and 7 stopped with `FormatError`, all of them on index arrays with topology 0x81 (next
      item).
    - After that fix, all 102 read and pass `schema.validate`:
      - 9,841 of 9,892 instances placed;
      - 10,617 meshes, 30,657 primitives and 9,049,522 triangles;
      - 4,525 occluder primitives left out.
    - Left out and counted: 94 primitives outside their box, 58 with unresolved buffers, 45 meshes with nothing
      readable, 7 texture bindings and 10 external references not resolved, and the shear of 1,098 transforms.
  - **Topology 0x81:** a quarter to a third of the index arrays in some cores (298 and 386 in two cores). Their
    payload size is the same as topology 1's.
    - Read as triangle lists, 94 % of their sampled faces agree with the vertex normals, against 91 % for
      topology 1 (37,685 and 65,766 triangles sampled).
    - They are now read the same way and counted (`kz3_index_arrays_with_topology_flag_0x80`). ASSUMPTION: the
      flag does not change the layout.
- 2026-12-20 17:59: independent review (lane2 reviewer). Re-ran `tests/run.sh` under a temporary HOME and XDG with
  `systemd-run --user --scope -p MemoryMax=8G`: exit 0, the same counts as the lane recorded. Two gaps found and fixed:
  - **Planted fault not caught:** the "indices reach past the vertex array" guard (`>=` made `>`) passed every
    test. With that fault an index equal to the vertex count raises an `IndexError` (CLI exit 1) instead of a
    `FormatError`. New `GuardTest.test_indices_past_the_vertex_array` catches it (verified: it errors with the
    fault, passes without); `GuardTest.test_index_range` covers the index-range guard.
  - **LOD cycle hung:** a `LodMeshResource` whose first level names itself looped for ever (verified: killed by a
    15 s timeout). Each LOD hop now counts towards `MAX_DEPTH`, so it stops with `FormatError`.
    `GuardTest.test_lod_cycle` covers it (verified: it hangs without the fix, passes with it).

## Tests

- `nix develop ./nix -c tests/run.sh OUT` (last run 17:40, after the topology fix):
  - 49 pure tests OK (52 after the review's `GuardTest`), round trip PASS (89 checks), tools PASS (30 checks),
    then the kz3 CLI test below; exit 0;
  - run on the build machine under a temporary HOME and XDG, `systemd-run --user --scope -p MemoryMax=8G`.
- `nix develop ./nix -c tests/kz3_cli.sh OUT`: "kz3 glb: 23 checks passed", then "kz3 cli: 4 checks passed".
- `tests/test_core.py`: `test_real_formats_folder_loads` expected no format packages. It now expects `kz3`, and that
  every loaded package registers readers of its own title.
- **Planted faults in the code** (2026-12-20 17:20, each in a throw-away `git archive` copy, then deleted). Each one
  made the tests fail:

  | Fault planted | What failed |
  |---|---|
  | Mesh cache off (no instancing) | `test_instancing`, `test_counts`, `BoundsTest` |
  | Bounding-box check off | `BoundsTest` |
  | UV pairs swapped | `test_quad_mesh` |
  | Trailing-bytes check off | `test_trailing_bytes` |
  | Texture slots dropped | `test_materials`, plus 4 GLB checks in `kz3_cli.sh` (alpha, base texture, slots in extras, image count) |
  | `FormatError` made a plain `ValueError` | `kz3_cli.sh` ("exited with 1, expected 2"), plus 4 `StrictTest` cases |

  The data faults (bad magic, truncation and so on) are planted by `StrictTest` and `PayloadTest` on every run.

## Open points (for whoever continues)

- **Not read yet:**
  - skinned meshes (`RegularSkinnedMeshResourceNG`: `hammer.py` reads their `VerticesSkin` for the bind pose);
  - entity placeholders and their models. ASSUMPTION: most primitives that use streamed vertex arrays belong to
    these; in the one beach core, 4,277 primitives use streamed arrays and the placed meshes read only 369;
  - non-DXT textures;
  - shear.
- **ASSUMPTIONs to settle with a fidelity reference:**
  - the UV v-flip rule;
  - the roles of the samplers other than `inSampler0` and `inSampler_LM` (which is the normal map?);
  - the byte order of the vertex colours;
  - the meaning of texture header byte 6 and of `TextureBinding.PackedData` (both kept raw).

## Requests

- **Local build (godot-port-tools localbuild/):** a step that dumps the RTTI schema JSON from the player's own
  decrypted executable and passes it as `rtti=`. The frozen KZ3 port's `tools/rtti_dump.py` does it. Spindle holds
  no game-derived data, so it cannot ship the schema.
- **Core:**
  - A `ReaderError` in `spindle/core` would read better than subclassing `SchemaError`. Readers raise it for bad
    input so the CLI exits with 2.
  - `nix flake check` runs `tests/test_kz3.py` (in its `core` check) but not the CLI test `tests/kz3_cli.sh`;
    `tests/run.sh` runs both.
