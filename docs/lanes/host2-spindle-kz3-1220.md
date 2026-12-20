# Lane report: host2/spindle-kz3-1220 (Killzone 3 reader)

Last updated 2026-12-20 17:10 CST by the host2 lane (lane2).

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
| Real-data smoke run (counts only) | see Log |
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

## Tests

- `nix develop ./nix -c tests/run.sh OUT`: 49 pure tests OK, round trip PASS (89), tools PASS (30), then the kz3 CLI test below; exit 0 (run on the build machine under a
  temporary HOME and XDG, `systemd-run --user --scope -p MemoryMax=8G`).
- `nix develop ./nix -c tests/kz3_cli.sh OUT`: "kz3 glb: 23 checks passed", then "kz3 cli: 4 checks passed".
- `tests/test_core.py`: `test_real_formats_folder_loads` expected no format packages. It now expects `kz3`, and that
  every loaded package registers readers of its own title.

## Requests

- **Local build (godot-port-tools localbuild/):** a step that dumps the RTTI schema JSON from the player's own
  decrypted executable and passes it as `rtti=`. The frozen KZ3 port's `tools/rtti_dump.py` does it. Spindle holds
  no game-derived data, so it cannot ship the schema.
- **Core:**
  - A `ReaderError` in `spindle/core` would read better than subclassing `SchemaError`. Readers raise it for bad
    input so the CLI exits with 2.
  - `nix flake check` runs `tests/test_kz3.py` (in its `core` check) but not the CLI test `tests/kz3_cli.sh`;
    `tests/run.sh` runs both.
