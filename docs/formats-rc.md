# Ratchet & Clank readers (`formats/rc/`)

The R&C readers turn data from the player's own copy of a game into the core's neutral scene
([core.md](core.md), `core/schema.py`). They import no `bpy`: Blender building and glTF export are the core's job.

**Credit.** The readers are adapted from rc-blender (commit `7854bda`), the R&C Blender tool by the same author.
rc-blender's README cites
[Replanetizer's model fields](https://github.com/RatchetModding/Replanetizer/tree/2fbcaf62cfd608ae09d5d43bf31613bfc6a53688/LibReplanetizer/Models)
as format evidence for the HD layouts; that link is the only use of it here, and no Replanetizer code is copied. Field meanings
were also checked against independent RC1 format notes and a review of them (the corrections are applied).

**Tools of Destruction parts** that rc-blender lacked are ported from
[Insomniac_Blender](https://github.com/Tzeentchnet/Insomniac_Blender) (Insomniac Asset IO, GPL-3.0-or-later, release
0.7.9, commit `8e44152`), whose own notice credits InsomniaToolset, ReChimera and ReLunacy research. The ported files
and what they come from are listed in [CREDITS.md](../CREDITS.md); the comparison is in
[Tools of Destruction](#tools-of-destruction-insomniac_blender-comparison).

## Readers

| Id | Input | Options |
|---|---|---|
| `rc.level` | HD (`rc1`, `rc2`, `rc3`, `dlhd`): `PS3arc.psarc` or an extracted `levelN` folder. Later (`tods`, `qfb`, `acit`, `a4o`, `ffa`, `nexus`): a level's `level_cached.psarc` | `game` (required), `level` (HD only; default: the lowest in the source), `texture_dir`, `debug_dat` and `game_debug_dat` (tods) |
| `rc.actor` | Later profiles: a level's `level_cached.psarc` | `game` (required), `actors` (`cinematic`, the default, or `all`), `id`, `texture_dir`, `animations` and `debug_dat` (tods) |
| `rc.hd_actor` | HD profiles: `PS3arc.psarc` or an extracted `levelN` folder | `game` (required), `level`, `pack` (`engine`, the default, `mobyloadN` or `gameplay_mission_classes[N]`), `id`, `texture_dir` |
| `rc.collision` | tods: the level archive holding `collision.dat`, or the extracted `collision.dat` | `game` (`tods`), `game_debug_dat` |

`game` is one of the ten profiles: `rc1`, `rc2`, `rc3`, `dlhd` (the HD collection layout) and `tods`, `qfb`, `acit`,
`a4o`, `ffa`, `nexus` (the later IGHW layout). Options arrive as strings, as from `--option KEY=VALUE`.

Each reader declares these options, so a missing or unknown `game` (or one the reader does not take, such as `tods`
for `rc.hd_actor`), an unknown option name, or an `actors` or `animations` value outside its choices is refused
before reading, with exit 2 on the command line. In Blender, *File › Import › Game file* shows the selected reader's
options in its side panel: *Game* as a list of that reader's profiles, the texture folder and `DEBUG.DAT` files as
path fields, the rest as text.

**Texture folder.** Decoded textures go to `texture_dir`, or to a new temporary folder when it is not given; they are
never packed and never written into the player's folder. A `texture_dir` that is the input's folder, inside it or one
of its ancestors is refused (ValueError). For an extracted HD `levelN` folder the guarded folder is the one holding
the `levelN` folders, so a sibling of the level is refused too. Every file name starts with a source tag,
`<game>_level<NN>_` (HD) or `<game>_<level folder name>_` (later profiles), so several levels can share one folder; a
file that already exists with other bytes (another copy of the same level) is a ValueError, never overwritten.
The folder's path is not written into the scene's properties, so it never reaches the glTF extras: two conversions of
the same source give the same GLB whichever texture folder they used (the GLB embeds the images). In Blender each
image keeps its own file path, and the CLI's `--record FILE` lists the texture files a build used.

**Malformed input.** A read past the end of a source (`struct.error`), an index outside a table (`IndexError`) or a
missing lookup (`KeyError`) is reported as a ValueError naming the error, and a missing IGHW section a reader needs is a
ValueError naming the section. A PSARC block that zlib or lzma refuses is a ValueError too, `Corrupt PSARC <codec>
block N`, like a short block. In `rc.actor` and `rc.hd_actor` the same errors in one model skip that model and record
the reason as `actor.<name>.skipped` (prefixed `unreadable:` for the first three); the other models still read. The
CLI reports a reader's ValueError in one line and exits with 2.

```sh
blender -b --factory-startup --python-exit-code 1 -P spindle/core/cli.py -- \
    read rc.level /path/to/your/rc1/PS3arc.psarc out.glb --option game=rc1 --option level=0 --option texture_dir=/tmp/rc1-tex
```

### `rc.level`, HD profiles

- **Units and axes:** `units.up` is `"Z"` and `units.scale` 1.0 (the HD data is Z-up; rc-blender applied no axis change).
- **Terrain:** one mesh and one object per terrain chunk of the engine (`Terrain_NNNN`) and of each `chunkN` file
  (`Terrain_N_NNNN`, N ≥ 1; `chunk0` repeats the engine's terrain and is skipped, as in rc-blender). Positions, normals,
  UVs and colours come from the chunk's buffer slot; indices are rebased by the chunk's first vertex.
- **Ties and Shrubs:** one mesh per placed model (`Tie_NNNN`, `Shrub_NNNN` by model id) and one object per instance
  (`Tie_NNNN_IIIII`), sharing the mesh. Models with no instance are listed in the root's `rc_unplaced_tie_models` /
  `rc_unplaced_shrub_models`; an instance whose model is missing is an error.
- **Instance matrices:** the 112-byte instance holds four row vectors (p' = p·R + R3). The reader transposes them to
  the schema's column form and drops the w lanes from the transform; the object gets translation, rotation and scale
  (`rc_matrix_not_trs: true` when the 3x3 has shear). The full 16 floats stay in `source_matrix` and the 64 bytes in
  `source_matrix_hex`: a Shrub's +0x3C is a u32 (vertex count << 16 | alpha, also kept as `rc_shrub_word_3c`), and
  a NaN bit pattern there would not survive the float text.
- **Materials:** one per (texture id, draw kind, batch flags byte). Names: `Texture_NNNN_<Kind>_<flags hex>`, or
  `Special_<signed id>_<Kind>_<flags>` for ids ≥ 0x80000000 (no texture; RC1's PPU treats batch +0 as a texture state
  record pointer, so "special" is rc-blender's reading only). A textured material has one texture slot, `base_color`
  named `diffuse`: the DXT1/3/5 texture as a DDS, with `wrap_s` from batch flags bits 0-1 and `wrap_t` from bits 2-3.
  GCM code 1 → `REPEAT`, 2 → `MIRROR`, 3 → `CLAMP`; code 0 is no GCM wrap value; ASSUMPTION: it is read as `CLAMP`
  (unverified against RSX; a reference capture settles it). The raw codes are the slot's `source` (`{"wrap_s": 0, "wrap_t": 1}` for flags 0x04), and the
  whole byte is the material's `batch_flags`. Alpha: Ties `CLIP` (RC1 alpha test GEQUAL 0xFF), Shrubs `CLIP` (GEQUAL
  0xBE), terrain opaque. The material states the game's test: `alpha_compare` `GEQUAL` with `alpha_cutoff` = ref/255
  (1.0 for Ties, 190/255 for Shrubs; the byte is `round(alpha_cutoff * 255)`). glTF and Godot keep alpha >=
  `alphaCutoff`, which the export writes half a step below the reference byte (254.5/255 for Ties, 189.5/255 for
  Shrubs; see [core.md](core.md#alpha-cutoff)), so the export keeps exactly the texels the game keeps, in float32 or
  double. The core's Blender preview is 1 - (alpha < that cutoff), so Blender keeps the same texels (every Tie texel, at 1.0); `tests/blender_rc.py` checks alpha at the reference is kept and one
  8-bit step below is dropped. ASSUMPTION: the RC1 alpha references hold for rc2, rc3 and dlhd. Not represented: RC1 draws Ties a second
  time (`func_0055AF80`) for the translucent remainder with blending (ASSUMPTION from the PPU notes), so partly
  transparent Tie texels are dropped by the single CLIP material. `depth_write` is the texture entry's byte +0x20 ==
  0xFF (RC1 PPU: depth write on), on every material of that texture; special ids have no entry and no `depth_write`.
- **Textures:** DXT data is copied unchanged into `<texture_dir>/<game>_level<NN>_Texture_NNNN.dds`. A texture whose format byte is not
  134/135/136 is not written; its material has no texture and the root records `texture.<name>.unsupported_format`.

### `rc.level`, later profiles

- **Input:** `level_cached.psarc`. When the companion `level_textures.psarc` (tods, qfb) or `level_uncached.psarc`
  (the other four) sits beside it, the larger mips are read from it (read-only); the root records `rc_companion`.
- **Units and axes:** `units.up` is `"Y"`; `units.scale` is 0.9144 for tods and qfb (yards) and 1.0 for the others.
  rc-blender multiplied positions by that factor and rotated the scene to Z-up; here both are left to the core.
- **Ties:** one mesh per Tie model (`Tie_<uid hex>`, its parts concatenated with one material per part) and one object
  per placement (`Tie_<zone>_<index>`) sharing it. Vertex positions are int16 x the Tie's scale. Matrices as in HD.
- **Terrain:** one mesh and object per terrain row (`Terrain_<zone>_<index>`), vertex positions int16 / 256, the
  object at the row's position / 256.
- **BakedLight:** the vertex's fourth int16 as `min(1, |l| / 16384)`, written as grey vertex colours (linear).
  rc-blender kept it in a float attribute named BakedLight (TODO(schema): mesh attributes).
- **Materials:** one per shader record (`Shader_<uid as 8 hex digits>`). Each decoded binding becomes a texture slot
  named after its role (`Diffuse`, `Normal`, `Packed`, `Detail`, `Effect A`, `Effect B`) with `source` `{"slot": i,
  "texture_key": hex}`. `Diffuse` is the `base_color` slot (sRGB). The others are Non-Color textures in `other` slots:
  recorded (the core keeps them in the material's `spindle_textures` extras), not connected. No wrap is known for
  these profiles, so slots keep the default `REPEAT`, as rc-blender's image nodes did. Render mode 1, 3 and 6 →
  `BLEND`; 4 and 5 → `CLIP` at 0.5; 2 (additive) → `BLEND` with `blend` `ADD` (`src` `SRC_ALPHA`, `dst` `ONE`,
  `equation` `ADD`: colour times alpha added over what is behind). The `BLEND` modes carry `blend` `ALPHA`; both keep
  the byte as `blend.raw.render_mode`. These are rc-blender's readings of the mode byte. No depth write is known for
  these profiles. A shader id with no record gets a plain placeholder material and `missing_shader` (rc-blender
  stopped with an error).
- **Normal maps** are not connected (no `normal` slot): their channels are not a standard tangent map. The `Normal`
  slot's `source` records `normal_encoding` (x from alpha for DXT5 or red for the two-channel format, y = 1 - green, z
  rebuilt) when rc-blender would have decoded one (flags bit 3, format 8 or 11). Packed gloss (flags bit 2, six-slot
  layout) is recorded in the `Packed` slot's `source` as `roughness_from = "1 - packed red"`.
- **Textures:** DXT (formats 6, 7, 8) as DDS; swizzled ARGB8, RGB565, ARGB4444 and two-channel 8-bit (5, 4, 3, 11)
  unswizzled to PNG. Named `T_<id as 8 hex digits>_color` or `_data` (files prefixed with the source tag).

- **Tools of Destruction additions** (`tod_level.py`, ported from Insomniac_Blender). Each is optional: a malformed
  part (UV animations, the lightmap pool, Shrubs, Foliage, environment cubemaps, gameplay Mobys) is recorded on the
  root as `<part>.error` (`uv_animations`, `lightmaps`, `shrub`, `foliage`, `cubemap`, `gameplay`) and skipped, with
  the objects and meshes it had added removed, so the Ties and terrain still import (Insomniac_Blender warns and
  skips UV animations and cubemaps in the same way). One lightmap or one cube that cannot be decoded is recorded as
  `lightmap.<i>.error` or `cubemap.<i>.error` and the others still read.
  - **Baked lightmaps.** The 0x5400 pool holds 0x20-byte texture descriptors of baked light colour (format word
    +0x06: GCM byte in the high byte, location in the low two bits, 1 = textures.dat). A Tie placement's u16 at +0x5A
    and a UFrag's at +0x4E index it (0xFFFF: unlit); the object records `lightmap_index` (and a Tie its raw +0x60
    `lightmap_scale`, unproven and not applied). Each pool entry used is decoded once into `texture_dir` as
    `LM_<index>` (DXT as DDS, ARGB8/RGB565/ARGB4444/G8B8 as PNG, swizzled or linear) and listed in the scene's
    textures; the object names it in `lightmap_texture` (`TODO(schema): lightmaps`: no per-object texture binding, so
    nothing composites it). An entry that is not in textures.dat or not decodable is recorded on the root
    (`lightmap.<i>.not_local`, `.unsupported_format`, `.error`), with its 32-byte `entry` and `format`. With a pool
    stride other than 0x20 (`lightmaps.error`) the objects keep only `lightmap_index`.
  - **Lightmap UVs** become the mesh's UV layer 1 (v flipped like layer 0): a UFrag's half2 at vertex +0x0C; a Tie
    mesh's half2 stream after the Tie's vertex block (header +0x14 plus the largest (first + count) x 0x14 of its
    meshes, plus the mesh's +0x06 index x 4), present when the mesh's +0x0E byte is set. As in Insomniac_Blender,
    a stream outside -0.01..1.01 or not finite is not used (`lightmap_uv_rejected`); parts without one get (0, 0).
    `lightmap_uv_parts` lists the Tie parts that have it.
  - **Animated UVs** (0x5C00: three counts, then 0x40-byte UFrag, Tie and Moby records): a UFrag's or Tie mesh
    part's record is kept raw in the mesh's `uv_animation` (scroll per second, rotation per 60 Hz frame, applied as
    -angle, and the record offset). Nothing animates it yet (the schema has no UV animation).
  - **UFrag ids:** the row's u64 at +0x00 as `ufrag_id`.
  - **Shrubs.** 0xB100 holds 0x30-byte descriptors (vertex byte offset +0x00 and index offset in u16 units +0x04
    into vertices.dat, index count +0x08, shader index +0x20). Vertices are 14 bytes: int16 position / 256 (source
    units, as the terrain), a runtime word, half2 UV, a runtime word. One mesh per descriptor (`Shrub_<offset hex>`).
    Placements come from the single container in 0x9540 (instance count, instance table, cluster count, cluster
    table, offsets within the container). A 0x60-byte cluster holds four (count, offset) ranges at +0x40, a 32-bit
    class mask at +0x4C (set bits taken from high to low and paired with the populated ranges) and the first instance
    at +0x54. A 0x40-byte instance holds the position, a uniform scale at +0x0C and two basis rows at +0x10 and
    +0x20; the third row is their cross product. Objects are `Shrub_0_<n>` in decoded cluster order (the order of
    `DEBUG.DAT`'s Shrub instance names), with `shrub_class`, `cluster`, `source_instance`, `source_offset` and the
    64 instance bytes (`source_instance_hex`). Ranges out of bounds, a mask that disagrees with the ranges, an
    instance used twice or never, or a non-finite transform is `shrub.error`.
  - **Foliage.** 0xA200 holds 0xB0-byte descriptors: texture ordinal in the 0x5200 table (+0x08), branch vertices
    (+0x18) up to the card corners (+0x40), four branch LODs (u32 index offset, u16 count) at +0x20, card centres
    (+0x44), the used card-LOD count (+0x48) and five card LOD ranges (u16 begin, u16 end, f32 threshold) at +0x50.
    Branch vertices are 20 bytes (half position x4, half2 UV at +8); the first non-empty branch LOD is read. Card
    corners are half (size x, size y, u, v), centres half3 plus a runtime word, four corners per centre; LOD 0 is
    expanded to centre + (size x, size y, 0) and two triangles per card, (0, 1, 2) and (3, 0, 2), as
    Insomniac_Blender does (the cards face the camera in game; that is not reproduced). The other LODs stay raw in
    the mesh's `branch_lods` and `card_lods`. The material `Foliage_T<ordinal>` is the ordinal's texture, `CLIP` at
    0.5 (ASSUMPTION: no game alpha reference is known) and double-sided. Placements are 0xE0-byte rows of 0x9340: a
    row-vector matrix at +0x00 and the descriptor pointer at +0xC4 (an unknown descriptor is `foliage.error`).
    Objects are `Foliage_0_<n>` with the matrix kept as for Ties.
  - **Shader constants** (`shader_constants`): besides the raw record, tods materials record the Tie use bits
    (+0x10: 0x01 parallax, 0x02 packed, 0x04 cube reflection, 0x08 normal map, 0x10 detail map) as `tod_use_bits`
    and the whole byte in hex as `tod_use_bits_value` (bits 0x20-0x80 have no name), the control bytes
    +0x12..+0x13, constant group 1 (+0x30), the reflection tint (+0x40), the parallax scale and bias (+0x50, +0x54)
    and the detail tiling (+0x58, also the `Detail` slot's `source.uv_tiling`). They follow
    ReLunacy's reading as Insomniac_Blender records them; none is composited (the detail and parallax graphs are not
    verified). The render modes are read as before; they agree with Insomniac_Blender's table (0 opaque, 1/3/6
    blend, 2 additive, 4/5 clip).
  - **Texture format 1 (B8)**, one 8-bit channel, swizzled, is written as a grey PNG with full alpha (ASSUMPTION:
    a plain value, as Insomniac_Blender decodes it). Read for tods only; code 3 already keeps alpha in the high
    nibble and code 4 is RGB565, the corrections Insomniac_Blender notes.
  - **Fog, bloom, lights** (`tod_environment.py`; `TODO(schema): lights, fog, world`). The single 0xF0 fog
    record of 0x7100 and 0x80 lighting root of 0x8B00 are kept as hex (`environment.fog_record`,
    `environment.lighting_record`) and decoded on the root: fog colour (+0x40) and near, far, amount (+0x4C), bloom
    when +0x70 is set (mip weight, history, extract scale, exponent, intensity; colour extract +0x8C), lighting
    version, light-volume count, ambient (+0x20), two directional light colours (+0x30, +0x40) and unit directions
    towards the lights (+0x50, +0x60). A fog that fails Insomniac_Blender's plausibility check (0 <= near < far,
    amount within 0..1) is recorded as `environment.fog_implausible`, not dropped. How fog reaches the GPU is not
    known, so these are authored values, not a visual match.
  - **Environment cubemaps.** 0x5920 holds 0x20 descriptors with the cube bit (format word bit 2); each cube's six
    faces (+X, -X, +Y, -Y, +Z, -Z, the OpenGL order) carry their mip chains padded to 128 bytes, in main memory
    relative to section 0x9650 (location 2) or in textures.dat (location 1). The top mip of each face is written as
    `Cube_<i>_<px|nx|py|ny|pz|nz>` (Non-Color: the cubes are HDR, RGB a tint and alpha a shared exponent whose scale
    is not known) and listed on the root (`cubemap.<i>.faces`, `.entry`, `.format`). A UFrag's byte +0x59 selects
    one (`cubemap_index`). A descriptor without the cube bit, a face that is not square or an overrun is
    `cubemap.<i>.error` (that cube is skipped; a descriptor stride other than 0x20 is `cubemap.error`). A format code
    with no known texel size (not 1-8 or 11) has no face stride and is `cubemap.<i>.unsupported_format`, before any
    overrun check.
  - **Gameplay Mobys.** When the cache holds `gameplay.dat`, each 0x48-byte row of its 0x7340 section becomes an
    empty `Moby_0_<n>` (the models are `rc.actor`'s; `moby_index` is the 0xD100 row, `rc.actor`'s `id`): position
    +0x18, ZYX Euler rotation +0x24 (radians, Rz Ry Rx), uniform scale +0x30, Moby index +0x3C. ASSUMPTION (from
    Insomniac_Blender, which converts main.dat's yards but not these): gameplay positions are metres, so the
    translation is divided by 0.9144 to stay in source units; the stored floats are `source_position` and the row is
    `source_record_hex`. The row's first word points to an IGHW 0.2 class block whose 0x25200 payload starts with the
    class number (`class_id`; a null pointer means none, a malformed block is recorded as `class_error`).
  - **Names from the player's DEBUG.DAT files** (`tod_names.py`). The reader never searches for them: the player
    names them. `debug_dat` is the level's own `PS3_GAME/USRDIR/BUILT/LEVELS/<level>/DEBUG.DAT` (loose beside the
    archives on the disc); its tables are index-parallel to main.dat and gameplay.dat: prototypes {u64, u32 name,
    u32 0} (Mobys 0x9480, Ties 0x9280, Foliage 0x9380, Shrubs 0x9580), instances {guid[16], u32 name, u16 zone, u16 0}
    (Mobys 0x73C0, Ties 0x72C0, Foliage 0x74C0, Shrubs 0x7560 in decoded cluster order) and shaders (0x5D00, name
    +0x08, four texture source paths +0x20). Names go to `source_name` (meshes for prototypes, objects for
    instances with `source_guid`, printed as a little-endian GUID, and `source_zone`; materials with
    `source_texture_paths`); object names stay numeric. A table whose count differs from the records decoded is not
    used and is recorded as `debug_names.<table>.mismatch`. `game_debug_dat` is `PS3_GAME/USRDIR/BUILT/GAME/DEBUG.DAT`:
    its 0x25600 enum rows ({u32 strings, u32 count, u32 count, u32 flags}; row 0 names the tables) give
    `kVTGenEnums`, indexed by class number, as `class_name`. A class row that is not dense is an error. The section
    ids and layouts follow ReLunacy's research, as Insomniac_Blender notes. `rc.actor` takes `debug_dat` too, for the
    Moby prototype names (`source_name` on the armature).

### `rc.actor`, later profiles

- **Which models:** by default the Moby models the level's cinematics name (their 0x17400 actor rows), as rc-blender
  did with `--rigs`; `actors=all` reads every model in `mobys.dat` (asset-lookup profiles) or every 0xD100 row (tods,
  qfb); `id` reads one (`0x...` uid, or the row index for tods and qfb) and does not parse the cinematics. A model
  that does not decode is skipped and recorded as `actor.<uid>.skipped` (with the reason) or `actor.<uid>.missing`; no
  model at all is an error. `<uid>` is the uid in hex, or the row index in decimal for tods and qfb (in names and
  `source_actor_id` alike).
- **Skeleton:** one bone per joint (`Joint_NNN`), rest matrix = the stored 64-byte matrix transposed to column form.
  Parent -1 or itself = root. When a parent comes after its child, bones are reordered parents-first (names keep the
  source index; skin joints follow). Each actor is an armature object `Actor_<uid>` and a skinned mesh object
  `Actor_<uid>_Skin`.
- **Mesh:** the primitives of the default segments (mask at header +152, or +112 for tods/qfb). Positions int16 x the
  model's scale; UVs half floats, v flipped. Weighted vertices (28 bytes): four palette slots and four byte weights
  summing to 255; rigid vertices (20 bytes): bone = palette[|tag| / 3] for tag = 3k + 1.
- **Weights** are stored as byte/255, without rc-blender's renormalisation, with skin `normalize: false`: Blender keeps
  them raw; glTF export normalises `WEIGHTS_0` and flags the mesh `spindle_skin_weights: "raw"` in its extras.
- **Materials** as for `rc.level` (shader records).
- **Inline animations (tods)** (`animations`, `on` by default for tods, refused for the other profiles), ported from
  Insomniac_Blender: the Moby record's count at +0x16 and table of absolute `main.dat` pointers at +0x24 lead to
  0x3A-byte clip headers (flags +0x02: bit 0 looping, bit 1 additive, bit 2 packed stride, 0x200 delta position and
  scale; bones +0x04, frames +0x06, name +0x08, rate +0x18, control +0x20, frames +0x24, stride +0x32, reference,
  16-bit and 8-bit track counts +0x34..+0x38). The control block holds the reference rotations (int16 x4 per bone),
  reference values, the three track-mask lists (u16: bone << 6, kind << 4 (0 rotation, 1 scale, 2 position),
  component << 2, marker 2), the 8-bit bases and the blend bytes, each array padded to 16 bytes. Tools of
  Destruction rules: an 8-bit value is shifted left by two and added to its base with 16-bit wrapping; strides are
  rounded up to 16 bytes; with no 8-bit tracks and the minimum aligned stride the stored records are (filler, real)
  pairs, so decoding starts at the second record with the stride doubled and the frame count and rate halved.
  Positions and scales are int16 / (0x8000 >> shift), with the skeleton's shifts at +0x12 and +0x10. Each clip is a
  skeleton animation `Actor_<id>_<clip name>` at its frame rate, with a track per animated bone. Track values are the
  schema's pose values: rest local^-1 x the decoded local transform, where the rest local comes from the same stored
  bind matrices the skeleton's bones carry (ASSUMPTION: the binds are rigid, as Blender's edit bones hold no scale; a
  key that is not a TRS is counted in `animation.<n>.not_trs_keys`). Rotation signs are kept continuous between keys.
  The header's raw values go on the armature object (`animation.<n>.*`); a clip that does not decode is skipped and
  recorded as `animation.<n>.skipped`.
- **Not ported:** the cinematic root motion and joint tracks (`actor_builder`, `poses.py`). They need the cinematic
  clips (cameras, shots, object tracks). The schema now has cameras and object animation for them; porting the clips is
  open reader work.

### `rc.hd_actor`, HD profiles

- **Which models:** `pack=engine` reads the models resident in the engine (the table at header +0: count, then id and
  offset pairs); `pack=mobyloadN` a Moby load pack (rows: offset, uid, texture flag; textures inside the pack);
  `pack=gameplay_mission_classes[N]` a mission pack (rows: uid, offset; textures in the `.vram` beside it; one uid
  can appear once per bone count, so names carry `_b<bones>`). `id` keeps one model.
- **Decoding** follows rc-blender's `actor_model`: header (mesh, bone count at +8 or +9, binds, hierarchy, scale);
  binds are 64 bytes (rc1, rc2, rc3; 3x3 stored by columns) or 48 bytes (dlhd; three rows), translation x scale/1024,
  parent = hierarchy u16 at +14 / 64 (dlhd: byte +15 & 127); the rest matrix is the inverted bind. The raw binds and
  hierarchy records are kept on the armature object (`rc_bind_matrices`, `rc_hierarchy_records`). Vertices are 40
  bytes: position (x scale), normal, UV, four byte weights and four bone indices. A model outside this layout is
  skipped and `actor.<name>.skipped` records why.
- **Skin:** weights byte/255 as stored, zero weights dropped, skin `normalize: false` (as for `rc.actor`); no
  renormalisation and no `w0 = 0` fix-up (the RC1 SkinLightMoby job reads `w0 = 0` as 255 for vertices after the
  first; vertex 0 keeps 0). A vertex with no weight has no joints. The vertices the fix-up would change (index ≥ 1,
  first weight byte 0) are listed per mesh in the mesh's `w0_zero_vertices` (`TODO(schema): skin fix-up`), so a
  consumer can apply the job's rule.
- **Rigid models** (no bones, every vertex fully on bone 0) become a plain mesh object with `rigid_actor: true`.
- **Materials:** as in `rc.level` HD, draw kind `Moby`, alpha `BLEND` with `blend` `ALPHA`, `src` `SRC_ALPHA`, `dst`
  `ONE_MINUS_SRC_ALPHA` (the RC1 moby emitter's blend function; no raw GCM values are recorded). Pack textures are
  named with the pack prefix and get the same `texture.*` properties as engine textures (ASSUMPTION: pack entries use
  the engine's 36-byte layout, depth-write byte included, which gives the materials' `depth_write`). A texture a pack
  cannot supply uses the placeholder id -1, as in rc-blender, and records `actor.<name>.missing_texture`.
- **UV-less group:** `TODO(uvless group)`. The RC1 notes show vertices past the 40-byte group as 32-byte records
  (position, normal, weights at +24, bones at +28, no UV; sphere-mapped), counted by mesh +0x1A. rc-blender does not
  read them, so this port does not either: mesh +0x1A and +0x1C are recorded per mesh, and a model whose indices reach
  that group is skipped with that reason.
- **Not ported:** `Packs.resolve` (choosing a mission pack for a cinematic cast), `dl_frame` and `pose_samples` (HD
  cinematic joint frames). They belong with the cinematic clips.

### `rc.collision`, Tools of Destruction

Ported from Insomniac_Blender (`tod_collision.py`). `collision.dat` is a raw big-endian resource (not IGHW). Header
(0x80): record table +0x00 (0x80), record count +0x04, prototype blob +0x08 (right after the records), its length
+0x0C and end +0x30. Records (0x80): three padded basis rows, a translation with w 1, a bounding sphere, an AABB,
flags << 24 | component index at +0x70 (flags 0x00: world collision, component 0; 0x20: Tie collision), prototype
offset +0x74, collision group +0x78, prototype extent +0x7A, a reserved zero +0x7C. A prototype (quantisation marker
1, base offset 0x60) holds a signed int32 base at +0x60 and, from +0x70, groups of eight u16 X, Y and Z deltas whose
slots hold vertices 0, 4, 1, 5, 2, 6, 3, 7; a coordinate is (base + delta) / 1024 in yards (source units;
`units.scale` 0.9144). Face words: A = bits 18-26, B = bits 9-17, C = bits 0-8, surface flags = bits 27-31 (bit 0:
the player cannot wall-jump from it); one `kMaterialID` byte per face follows the faces (16-byte aligned). The
face-word layout was first decoded by @sowelilili; ReLunacy traced flag bit 0 and documented the material bytes and
the slot order, as Insomniac_Blender notes.

- One mesh per prototype (`Collision_<offset hex>`), one object per record (`Collision_Terrain_<n>` or
  `Collision_Tie_<n>`), the stored rows transposed into the placement's columns, with the record as hex.
- **Every source face is kept.** Insomniac_Blender drops repeated-index, zero-area and duplicate faces; here a face
  with a repeated vertex is set aside in the mesh's `degenerate` (the schema needs distinct vertices) and all others
  stay, in source order (`exact`).
- Each face's material is `Collision_<material byte>_<surface flags>`, with `collision_material_id`,
  `surface_flags`, `no_wall_jump` and, from the player's game-wide `DEBUG.DAT` (`game_debug_dat`), the `kMaterialID`
  name (`collision_material_name`; that row is head-flagged: values 1-8 are a hand-written head and the generated
  list restarts at 9). The per-face values are also kept in the mesh's `surface_flags` and `material_ids`.
- Insomniac_Blender's checks are kept as errors: records and blob where the header puts them, finite values, zero
  padding and translation w 1, a non-negative radius, an ordered box, flags 0x00 or 0x20, no component index on
  world records, aligned prototype ranges, one prototype not shared between world and Tie records or extents,
  marker 1, base offset 0x60, face and material data where the vertex count puts them, indices below the vertex count.

## Tools of Destruction: Insomniac_Blender comparison

Insomniac_Blender 0.7.9 targets the USA `BCUS98127` v02.00 disc. Its Tools of Destruction chain was compared with
Spindle's `tods` profile feature by feature. Spindle ports only what it lacked, adapted to the neutral scene: no
`bpy` in the readers, source units kept (yards, `units.scale` 0.9144; Insomniac_Blender converts to metres in the
reader), raw values kept, no triangle dropped or re-wound. Nothing is taken from Insomniac_Blender's bundled
catalogue (`games/catalog.py`, `ratchet_tod/data/*.json`, `tools/build_*_catalog.py`): names come only from the
player's own `DEBUG.DAT` files, given as options.

| Feature | Insomniac_Blender | Spindle before | Here |
|---|---|---|---|
| Archive topology | Opens any of `level_cached`, `level_uncached`, `level_textures` and overlays the siblings | `level_cached.psarc`, plus the companion `level_textures.psarc` for `texstream.dat` | Unchanged: the reader reads the file it is given and that companion |
| Moby models, skeletons, weights | All bangles; 0x14/0x1C vertices; palettes | `rc.actor`: the default segment mask, raw weights | Unchanged |
| Inline Moby animations | 0x3A headers, controls, 16- and 8-bit tracks; ToD rules (8-bit << 2, 16-byte strides, pair frames) | None | Ported: `rc.actor` (`tod_animations.py`) |
| Ties | 0x3400 headers, 0x40 meshes, shader at +0x28 | Same | Unchanged |
| UFrag terrain, Tie placements | 0x6200, 0x9240 | Same (positions / 256, row-vector matrices) | Gaps ported (`tod_level.py`): lightmap indices and UVs, UV animations, UFrag ids |
| Shrubs | 0xB100 descriptors, 0x9540 clusters | None | Ported (`tod_level.py`) |
| Foliage | 0xA200 descriptors (branches and sprite cards), 0x9340 placements | None | Ported (`tod_level.py`): branches and LOD 0 cards |
| Gameplay Moby placements, class names | `gameplay.dat` 0x7340; class block 0x25200; `kVTGenEnums` in the game-wide `DEBUG.DAT` | None | Ported (`tod_level.py`, `tod_names.py`): empties with class numbers, names from the player's file |
| Gameplay context | Paths, volumes, Clues, controllers, pods, areas, scents | None | Not yet (lower priority) |
| `DEBUG.DAT` names | Prototype, instance and shader names from the level's `DEBUG.DAT` | None | Ported (`tod_names.py`): from the player's file given as `debug_dat` |
| Materials | Render modes; Tie use bits, reflection tint, parallax, detail tiling; normal and packed channels | Render modes as here; slots; the 128-byte record raw | Gaps ported: the decoded shader constants (`tod_level.py`); texture format 1 (B8) |
| Streamed high-res mips | 0x9800 + `texstream.dat`, dimensions doubled | Same | Unchanged |
| Baked lightmaps | 0x5400 pool; Tie +0x5A and UV stream; UFrag +0x4E and vertex +0x0C | None | Ported: indices, UV layer 1, pool textures written and named (not composited) |
| Animated UVs | 0x5C00 | None | Ported: raw, in the meshes' properties |
| Level lights, fog, bloom | 0x7100, 0x8B00 | None | Ported (`tod_environment.py`): raw and decoded on the root (the schema has no lights) |
| Environment cubemaps | 0x5920 / 0x9650 | None | Ported: six top-mip faces per cube written and listed |
| Sky | 0x8150-0x8170 shells | None | Not yet |
| Collision | `collision.dat` records and quantised prototypes; `kMaterialID` names | None | Ported: new reader `rc.collision` (`tod_collision.py`), every face kept |

Not taken: the catalogue and its builder, the ISO and PARAM.SFO extraction (`core/iso.py`; Spindle reads the player's
own extracted files), the Blender node graphs, drivers and lamps (the core's job), and Insomniac_Blender's removal of
degenerate and duplicate collision faces (Spindle keeps every source face).

## Properties written

Values the schema has no field for are kept raw in the properties of what they belong to: a **mesh's** and a
**material's** own `properties` (the core makes them custom properties, then glTF mesh and material `extras`), and an
**object's**. Level-wide and texture values go on the **root object** (the first object, an empty named after the
level; every placed object is its child), because the schema's textures have no properties. A mesh with no schema faces
(every triangle degenerate) has no properties of its own: its values go on the root as `mesh.<mesh>.<key>`, with
`mesh.<mesh>.no_faces`.

| Where | Key | Value |
|---|---|---|
| root | `rc_reader`, `rc_game`, `rc_level` | reader id, profile, level number |
| root | `engine_sha256` | SHA-256 of the engine blob read (for write-back checks) |
| root | `rc_uv_convention`, `rc_winding`, `rc_vertex_colors` | the conventions below, as text |
| root | `rc_count_<group>` | objects per group (`tie`, `shrub`, `terrain`, `terrain_N`) |
| mesh | `source` | blob, record, vertex/UV/colour/index/batch offsets, stride, first, count: write-back provenance |
| mesh | `degenerate` | `a b c material b<batch>@<index position>;...` for triangles with a repeated vertex |
| root | `mesh.<mesh>.no_faces`, `mesh.<mesh>.source`, `mesh.<mesh>.degenerate` | a mesh with no schema faces: true, and its values |
| placed objects | `rc_no_faces` | the object's model has no schema faces: kept as an empty with its transform and source values |
| material | `texture_id`, `special`, `draw_kind` | source texture id (signed when special), Tie/Shrub/Terrain/Moby |
| material | `batch_flags` | raw flags byte; bits 0-1 wrap S, 2-3 wrap T (GCM 1 WRAP, 2 MIRROR, 3 CLAMP), also the slot's wrap |
| texture slot `source` | `wrap_s`, `wrap_t` | the raw 2-bit wrap codes of the batch flags (0 is read as `CLAMP`) |
| root | `texture.<tex>.source` | `engine` or the Moby pack holding the entry, and the entry's offset |
| root | `texture.<tex>.entry` | the 36-byte texture table entry, hex (engine and Moby pack textures alike) |
| root | `texture.<tex>.format` | format byte (134-136 DXT1/3/5) |
| root | `texture.<tex>.unsupported_format` | format byte of a texture not decoded |
| Tie/Shrub object | `rc_group`, `source_index`, `model_id`, `source_offset` | group, instance index, model id, instance offset in the blob |
| Tie/Shrub object | `source_matrix` | the 16 source floats (w lanes included), exact for non-NaN values |
| Tie/Shrub object | `source_matrix_hex` | the 64 matrix bytes as stored, as hex |
| Shrub object | `rc_shrub_word_3c` | instance +0x3C as a u32 (vertex count << 16 \| alpha) |
| Tie/Shrub object | `source_instance_tail` | instance bytes +0x40..+0x6F, hex (ambient, light selectors, model id, runtime fields) |
| Terrain object | `rc_group`, `source_index`, `model_id` | group (`Terrain` or `Terrain_N`), chunk index |
| later root | `placement_sha256`, `meters_per_unit`, `source_axes`, `rc_companion` | digest of main.dat/zones.dat, units, axes, companion archive name |
| later material | `shader_id`, `render_mode`, `shader_flags`, `program_id` | shader uid, raw mode and flags bytes, six-slot program id |
| later material | `source_shader_record` | the 128-byte shader record, hex |
| tods material | `tod_use_bits`, `tod_use_bits_value`, `tod_control_bytes`, `tod_constants_1`, `tod_reflection_tint`, `tod_parallax_scale`, `tod_parallax_bias`, `tod_detail_tiling` | decoded shader constants (recorded, not composited) |
| later material | `texture_id`, `normal_id`, ... `effect_b_id` | texture key per slot (hex) or `none` |
| later texture slot `source` | `slot`, `texture_key` | binding index (0 Diffuse to 5 Effect B), texture key (hex) |
| later texture slot `source` | `normal_encoding` (Normal), `roughness_from` (Packed) | see above |
| later material | `missing_*`, `unsupported_*` | slot with no local texture, or a format not decoded |
| later root | `texture.<tex>.format`, `.streamed_mip` | source format code; whether the companion's larger mip was used |
| later Tie object | `rc_group`, `zone_id`, `source_index`, `model_id`, `source_offset`, `source_matrix`, `source_matrix_hex` | zone uid (hex), placement index, Tie uid (hex), row offset in the zone, 16 floats, the 64 bytes as hex |
| later Terrain object | `rc_group`, `zone_id`, `source_index`, `source_offset` | zone, row index, row offset |
| tods Tie / Terrain object | `lightmap_index`, `lightmap_texture`, `lightmap_scale` (Tie), `ufrag_id` (Terrain) | baked lightmap pool index and its texture, the Tie's raw +0x60 scale, the UFrag's u64 id |
| tods mesh | `lightmap_uv`, `lightmap_uv_parts`, `lightmap_uv_rejected`, `uv_animation` | UV layer 1 source, Tie parts with lightmap UVs or with an implausible stream, raw UV animation records |
| tods Shrub object | `rc_group`, `source_index`, `model_id`, `shrub_class`, `cluster`, `source_instance`, `source_offset`, `source_instance_hex` | decode order, descriptor offset (hex), class bit, cluster, instance index and offset, the 64 instance bytes |
| tods Foliage object | `rc_group`, `source_index`, `model_id`, `source_offset`, `source_matrix`, `source_matrix_hex` | row, descriptor offset (hex), row offset, matrix as for Ties |
| tods Shrub / Foliage mesh | `source`, `degenerate`, `no_indices`, `branch`, `cards`, `branch_lods`, `card_lods` | descriptor fields, set-aside triangles, what was expanded, the LODs not read |
| tods foliage material | `foliage_texture_index`, `texture_id`, `unsupported_format` | the texture ordinal and record |
| collision root | `rc_reader`, `rc_game`, `source_sha256`, `meters_per_unit`, `rc_count_collision_terrain`, `rc_count_collision_tie` | reader, digest of collision.dat, units, records read |
| collision object | `rc_group`, `source_index`, `source_offset`, `collision_flags`, `component_index`, `collision_group`, `prototype_offset`, `source_record_hex` | the record's fields and bytes |
| collision mesh | `source`, `surface_flags`, `material_ids`, `degenerate` | prototype fields; per face, in source order, the flags and material bytes; faces set aside |
| collision material | `collision_material_id`, `surface_flags`, `no_wall_jump`, `collision_material_name` | the face class the material stands for |
| tods root | `environment.*` | fog and lighting records (hex) and their decoded values, `environment.fog_implausible`, `environment.error` |
| tods root | `rc_count_cubemap`, `cubemap.<i>.faces`, `.entry`, `.format`, `.unsupported_format`, `.unsupported_location`, `.error` | cubes written, their face textures, the descriptor and GCM format, why a cube was skipped |
| tods Terrain object | `cubemap_index` | UFrag +0x59, the cube it uses |
| tods root | `rc_count_shrub`, `rc_count_foliage`, `rc_count_moby`, `rc_gameplay` | placements read; why there are no gameplay Mobys |
| tods Moby object | `rc_group` (`Moby`), `source_index`, `moby_index`, `source_offset`, `source_record_hex`, `source_position`, `class_id`, `class_name`, `class_error` | gameplay.dat row, 0xD100 Moby row, row offset and bytes, stored position (metres), class number and name, or why the class block was not read |
| tods objects, meshes, materials | `source_name`, `source_guid`, `source_zone`, `source_texture_paths` | names from the player's DEBUG.DAT |
| tods root | `rc_debug_names`, `rc_class_names`, `debug_names.<table>.mismatch` | which name files were read; tables not used |
| tods root | `lightmap.<i>.entry`, `.format`, `.not_local`, `.unsupported_format`, `.missing`, `.error` | pool entries used: the 32 bytes, GCM format byte, and why one has no texture |
| tods root | `uv_animations.error`, `lightmaps.error`, `shrub.error`, `foliage.error`, `cubemap.error`, `gameplay.error` | an optional part that was malformed and skipped (the Ties and terrain still read) |
| actor root | `rc_skin_weights`, `actor.<uid>.skipped`, `actor.<uid>.missing`, `rc_count_actor` | weight convention, models not read and why |
| actor armature | `source_actor_id`, `source_offset`, `rc_skeleton_offset` | uid (16 hex digits) or row, model and skeleton offsets |
| actor armature | `rc_bone_flags`, `rc_bind_matrices` | per bone flags (bit 0: no scale inheritance), all bind matrices as stored |
| tods actor armature | `rc_animation_count`; `animation.<n>.name`, `.animation`, `.source_offset`, `.flags`, `.looping`, `.additive`, `.stored_frames`, `.stored_rate`, `.pair_frames`, `.tracks`, `.linear_speed`, `.not_trs_keys`, `.no_tracks`, `.skipped` | clips read; per clip (table order): its name, the scene animation, the header's raw values, whether the pair rule applied, keys that are not a TRS, or why it was skipped |
| tods actor root | `rc_animations` | whether inline animations were read |
| HD actor root | `rc_pack`, `source_sha256`, `actor.<name>.skipped`, `actor.<name>.missing_texture` | pack read, its digest, models not read, textures not supplied |
| HD actor mesh | `uvless_vertices`, `constant_colour_start` | mesh +0x1A and +0x1C, raw |
| HD actor mesh | `w0_zero_vertices` | vertex indices (≥ 1) whose first weight byte is 0: the job reads it as 255 |
| HD actor objects | `rc_group` (`Moby`), `source_offset`, `rc_scale`, `rigid_actor` | model offset in the blob, header scale |
| HD actor armature | `rc_bind_matrices`, `rc_hierarchy_records` | per bone in source order: bind floats as stored (16, or 12 for dlhd) and the 16-byte hierarchy record as hex (parent u16 at +14, or dlhd's byte +15 with bit 7) |

Lists are written as space-separated text (`%.9g`, exact for 32-bit floats) because properties hold no lists.

## What the schema extensions replaced, and what is still raw

Spindle's schema extensions for real formats ([core.md](core.md), "Extensions for real formats") replaced these
earlier stand-ins:
- wrap modes: texture slots with `wrap_s` / `wrap_t` (HD batch flags; code 0 read as `CLAMP`, raw codes in `source`);
- alpha compare: `alpha_compare` `GEQUAL` with `alpha_cutoff` ref/255;
- depth write: material `depth_write`;
- blend function: material `blend` (Moby `ALPHA`, later-profile `ADD`, raw render mode kept);
- vertex colour space and scale: mesh `color_space` `"linear"` and the HD terrain's `color_scale` 2.0;
- mesh and material properties: the meshes' and materials' own `properties`;
- raw skin weights: skin `normalize: false`.

No reader emits per-instance colours: the HD instance's ambient and light-selector bytes stay raw in
`source_instance_tail`, not decoded. Each of these is still kept raw, waiting for a schema field or reader work:

- `TODO(schema): object matrix` — instance matrices are decomposed to TRS; shear is flagged and the source matrix kept.
- `TODO(schema): degenerate faces` — the schema requires distinct face vertices.
- `TODO(schema): texture properties` — the schema's textures have no properties, so `texture.*` keys live on the root
  object.
- `TODO(schema): normal map encoding` — the `Normal` slot's `source.normal_encoding`; slots have no encoding field, so
  the map is recorded as an `other` slot and not connected.
- `TODO(schema): roughness texture` — the `Packed` slot's `source.roughness_from` (red is gloss; the schema's
  `metallic_roughness` role reads roughness from green).
- `TODO(schema): mesh attributes` — BakedLight rides in the vertex colours.
- `TODO(schema): bone inherit-scale` — `rc_bone_flags` bit 0.
- `TODO(schema): skin fix-up` — mesh `w0_zero_vertices` (HD Mobys: first weight byte 0 read as 255 after vertex 0).
- `TODO(uvless group)` — not a schema field: reading the HD Moby 32-byte UV-less vertex group (see `rc.hd_actor`).
- Cinematic clips (camera, shots, timed object tracks, actor root motion) and joint tracks: no longer a schema TODO
  (the schema has cameras and object animation); porting them is reader work.

## Fidelity choices (route B importer)

- **No triangle is dropped.** rc-blender skipped degenerate triangles and de-duplicated triangles across a model's
  batches (so one repeated under a second material was lost). Here every batch keeps its triangles, repeats included
  (every mesh is `exact: true`, so the core keeps a repeated face and records `spindle_exact_split`);
  degenerate ones go to the mesh's `degenerate` property with their batch and index position. A model whose triangles
  are all degenerate has no schema mesh (`mesh.<mesh>.no_faces` on the root), but every placement of it stays as an
  empty object with its transform, `source_matrix`, offsets and ids (`rc_no_faces: true`), in the HD and the later
  profiles alike.
- **No re-winding.** rc-blender's `winding.orient()` flipped HD triangles to agree with the vertex normals. Faces here
  keep the source order; winding repair belongs to the core, opt-in.
- **UV v flip** to the schema's v-up: `v = 1 - v_source`, recorded in `rc_uv_convention`. Out-of-range UVs are kept.
- **Vertex colours** are byte/255, not decoded as sRGB (rc-blender wrote them through `color_srgb`, so Blender
  linearised them), with the mesh's `color_space` `"linear"`. The game reads HD terrain bytes linearly with 128 as
  about 1.0: that x2 is the terrain mesh's `color_scale` 2.0 (the core puts it in the mesh extras), not applied to the
  colours. ASSUMPTION: x2 of byte/255 (128 → 1.004); byte/128 would differ by 0.4 %. BakedLight greys (later profiles)
  have no known scale.
- **Source units:** positions and matrices keep source values; `units.scale` holds metres per unit.
- **Alpha** follows the RC1 PPU's alpha test per draw kind (above) rather than rc-blender's dithered alpha link.
- **Textures:** written to `texture_dir` (or a new temporary folder), never into the player's folder, never packed.
  rc-blender stopped at an unknown texture format; here the material is kept untextured and the format recorded.
- **Normals** are the source normals, unnormalised.

## Local checks (opt-in, the player's own copy)

`spindle/formats/rc/local_checks/` replaces rc-blender's `verify_*.py` scripts, which checked exported
.blend files against the source. These check the neutral scene before Blender, with plain Python. Each needs an
explicit path to the player's own file and a texture folder outside (and not above) that file's folder; nothing
searches for game files, and neither `tests/run.sh` nor CI imports or runs them (unittest only discovers `tests/`).

```sh
python3 -m spindle.formats.rc.local_checks.check_level --game rc1 --level 0 /path/to/your/PS3arc.psarc /tmp/rc-check
python3 -m spindle.formats.rc.local_checks.check_actors --game a4o /path/to/your/level_cached.psarc /tmp/rc-check --option actors=all
```

- `check_level`: validates the scene; re-reads every placement's 64 matrix bytes and model id from the source at
  `source_offset` and compares the bytes with `source_matrix_hex` and the non-NaN floats with `source_matrix`;
  compares object translations with the matrices (scaled check, as rc-blender's verify.py did after its unit change);
  checks face and material indices and the texture files; for later profiles compares `placement_sha256`. Prints
  counts only. Exit 1 on any mismatch.
- `check_actors`: validates the scene and prints models read and skipped (with reasons), bones, and how many vertices
  have raw weight sums other than 1 or no weights. Exit 1 when no model was read.

Not ported: the write-back checks (verify_placements, verify_terrain, verify_winding: write-back is not part of these
readers), the cinematic checks (verify_cinematics, verify_poses, verify_face, verify_nexus_face, verify_sidebar,
verify_deadlocked: the clips and rigs they check are not ported yet).

## Tests and fixtures

`tests/test_rc_*.py` run under `tests/run.sh` with the other pure-Python tests. Every input is built in code by the
small writers in `tests/rc_fixtures.py` (`struct` and `zlib`/`lzma`): a blob allocator, a PSARC writer and an IGHW
writer. No binary blob is copied from anywhere.

- `test_rc_hd_level.py`: an rc1 and a dlhd engine with a Tie model (two instances, one scaled with w lanes 0.5), an
  unplaced model, a Shrub, a terrain chunk on buffer slot 1 and three textures, read from an extracted folder and from
  zlib and lzma PSARCs, plus a variant whose Shrub is all degenerate (its placement kept as an empty). Checks faces
  (repeat kept, degenerate set aside), UV flip, matrices and w lanes, materials, wrap slots (and code 0 read as
  `CLAMP`), depth write from the texture entries, DDS sizes and that textures land in `texture_dir`. Must-fail
  controls: little-endian fields, Tie batches in the 16-byte Shrub stride, a truncated engine, an unknown profile, a
  bad PSARC magic, a short PSARC block, a damaged zlib or lzma PSARC block, DXT format 137, a texture extent past the
  data, a texture folder in, inside or above the input (or beside an extracted level), a second copy of a level with
  other pixels into a shared texture folder. Two levels share one texture folder without clashing.
- `test_rc_later_level.py`: a qfb `main.dat` + `vertices.dat` + `textures.dat` cache (yard units, shaders keyed by
  row, a Tie with a repeated and a degenerate triangle, two placements, a terrain row), an all-degenerate a4o variant
  (placements kept as empties), and an a4o/acit asset-lookup cache (zones, ties, shaders with six-slot bindings,
  DXT1/DXT5/ARGB textures; the acit shader selector at +33). Must-fail controls: a bad IGHW magic, a little-endian
  resource version, a section past the resource end, 20-byte vertices read at the 24-byte terrain stride, a cache
  without `vertices.dat`.
- `test_rc_actors.py`: an a4o cache with one cinematic, one shader and one Moby: three bones with a parent listed
  after its child, a weighted and a rigid primitive in segment 0 and an invalid primitive in masked-off segment 1.
  Checks bone order and matrices, joints through the palettes, raw weights, the degenerate triangle and materials.
  Must-fail controls: weights summing to 254, rigid tags not 3k + 1, a byte-swapped tag, an unknown id, an HD profile,
  and the cache rewritten with damaged zlib and lzma blocks, which `rc.actor` and `rc.level` refuse as malformed input.
- `test_rc_tods.py`: the Tools of Destruction parts ported from Insomniac_Blender, on a synthetic `main.dat` with a
  two-bone Moby. Animations: a pair-frame clip (four stored records, two keys at half rate, a 16-bit position track
  checked as pose values, the untouched rotation from the control's reference) and an 8-bit clip (base + delta << 2
  with 16-bit wrapping), and frame 0 of an additive (0x02) and a delta (0x200) clip against known binds (bind rotation
  times reference, the blend-byte exclusion, bind + translation, bind x or + scale), with a plain clip as their
  control. Must-fail controls: a track mask with a bad marker (that clip skipped and recorded), an
  animation count without a table (the actor skipped), `animations=on` for another profile, the mask, wrap, shift and
  pair rules on their own. Lightmaps and UV animations: a Tie with a lightmap-UV stream, a lit and an unlit placement,
  a UFrag with a main-memory pool entry, a 2x2 ARGB8 pool texture, a UFrag and a Tie UV animation. Must-fail
  controls: an out-of-range stream (rejected, one UV layer), a Moby tag in the Tie block, a pool stride of 0x10 and a
  pool texture of width 3 (each recorded, the Ties and terrain still read). Shrubs
  and Foliage: two Shrub classes in one cluster (class order high to low, instancing, int16 / 256 positions), a
  foliage branch and one card. Must-fail controls: a class mask with more bits than ranges, an instance count below
  and above the clusters' ranges, a foliage placement pointing outside the descriptors (each recorded as the part's
  error, its placements and meshes removed, the rest of the level read). Names and gameplay
  Mobys: a synthetic level DEBUG.DAT, game-wide DEBUG.DAT and gameplay.dat (class block, ZYX rotation, metres to
  yards, a null class pointer). Must-fail controls: a table with fewer names than records (not used, recorded), a
  class block of the wrong IGHW version (recorded), a gameplay section of the wrong stride (recorded, no Moby
  empties), a class row that is not dense, a `debug_dat` that is not a file. Materials: the
  shader constants of a crafted record, B8 texels. Must-fail control: B8 in another profile stays unsupported. Environment:
  a fog and bloom record, a lighting root, a 2x2 main-memory cube and an 8x8 two-mip cube (every face's texels, so
  the face stride covers the mip chain). Must-fail controls: a fog with far below near
  (recorded), a cube descriptor without the cube bit and a cube overrunning 0x9650 (each recorded, the cube skipped),
  a cube of unknown format in a short 0x9650 (unsupported, not an overrun). Collision: a
  `collision.dat` with a world and a Tie prototype (slot order, (base + delta) / 1024, a degenerate face set aside,
  materials per byte and flags, a head-flagged kMaterialID row). Must-fail controls: quantisation marker 2, a
  prototype shared by world and Tie records, non-zero reserved prototype data, a world record with a component index,
  another profile. `tests/blender_rc.py` builds the tods actor (its clips become actions and glTF animations), level (Shrubs, Foliage, the lightmap UV layer, cube faces) and collision in Blender and exports them.
- `test_rc_hd_actors.py`: resident models in an rc1 and a dlhd engine (a three-bone chain with a degenerate triangle,
  a special texture id, a vertex with no weight and one whose weights sum to 100 with a first weight of 0, checked as
  raw byte/255 and listed in `w0_zero_vertices`; a rigid model; a model weighting a bone past the count), a
  `mobyload2` pack and a mission pack with its `.vram`, and the UV-less group TODO. Must-fail controls: 64-byte binds
  read in the dlhd layout, an unknown pack, a truncated model table.
- `blender_rc.py` (run by `tests/run.sh` after the core round trip and the tools test, inside `nix develop ./nix`):
  builds four of those synthetic scenes in Blender with the core and exports them as GLB. Checks Tie instancing,
  positions after the axis and unit conversion (qfb yards to metres, back to Y-up in glTF), DDS and PNG textures
  loading, the `MASK` export of Tie and Shrub materials with `GEQUAL` ref/255 (half a step below the reference byte), the samplers' wrap (Tie
  `MIRROR`, Shrub `CLAMP`) and the raw wrap codes in the material extras, mesh and material properties as custom
  properties and extras, depth write and the Moby blend in the material extras, terrain colours kept linear with
  `color_scale` 2.0 in the mesh extras, the actor armatures, bone parents and vertex groups, and the rigid HD model.
  It checks that the repeated Tie triangle survives (3 faces, with `spindle_exact_split` recorded). The Blender preview keeps texels at the
  alpha reference, as the game and the export do (checked, not a note). Raw skin weights are checked kept in Blender (HD actor vertex
  1: 100/255) and flagged raw in the mesh extras. Two conversions of the rc1 and the qfb level, each from its own
  temporary root with the default texture folder, give byte-identical GLBs with no path in their JSON.
- `test_rc_paths.py`: the four texture-writing readers (`rc.level` rc1 and qfb, `rc.hd_actor`, `rc.actor`), each read
  twice from separate temporary roots with the default texture folder: apart from each texture's own path the two
  scenes are identical, and no value is an absolute path or names a texture folder (a given `texture_dir` included).
  Must-fail control: a path planted in a mesh property is found, and a changed scene compares unequal.

```sh
python3 -I -W error::ResourceWarning -m unittest discover -s tests   # pure Python, no Blender
nix develop ./nix -c tests/run.sh                                     # plus the core, tools and R&C Blender tests
```
