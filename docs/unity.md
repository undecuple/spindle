# Using the output in Unity

Spindle's exports are tuned for Godot, but they're standard glTF 2.0, so Unity can load them with Unity's own
**glTFast** package (`com.unity.cloud.gltfast`). Spindle ships no Unity code. This page lists what carries over and
what doesn't.

The glTFast facts below come from its 6.0 manual:
[features](https://docs.unity3d.com/Packages/com.unity.cloud.gltfast@6.0/manual/features.html),
[editor import](https://docs.unity3d.com/Packages/com.unity.cloud.gltfast@6.0/manual/ImportEditor.html),
[runtime import](https://docs.unity3d.com/Packages/com.unity.cloud.gltfast@6.0/manual/ImportRuntime.html) and
[known issues](https://docs.unity3d.com/Packages/com.unity.cloud.gltfast@6.0/manual/KnownIssues.html). Where
that manual says nothing, this page says so instead of guessing.

## Importing

- Install glTFast from the Package Manager. Its features page states Unity 2020.1 or newer.
- **In the editor**, copy the `.glb` into `Assets/`. glTFast is the default importer for `.glb` and `.gltf`, and it
  makes a prefab with the meshes, materials, textures and animation clips.
  - A glTF Separate export (`.gltf`) needs its `.bin` and image files copied alongside, with the same relative paths.
  - The `.instance-colors.bin` sidecar isn't a glTF file, and nothing reads it (see Extras).
- **At run time**, load the file with glTFast's `GltfImport` or its `GltfAsset` component.

## Axes and units

- **Blender scenes:** Spindle's scenes in Blender are Z-up.
- **Exports:** they're Y-up, as glTF requires (`export_yup`). Readers convert source units to metres
  (`units.scale`), and glTF's unit is the metre, so one Unity unit is one metre. glTFast's manual doesn't mention
  units or rescaling.
- **Handedness:** glTF is right-handed and Unity is left-handed, so an importer must mirror one axis. glTFast's
  manual doesn't say which one. To check, import a scene whose left and right are easy to tell apart (text, a
  numbered prop) and compare it with Blender or Godot. Never fix a mirror by scaling an object by -1, because that
  turns the faces inside out.

## Meshes

- **Positions, normals, UV sets, vertex colours (`COLOR_0`), skins and alpha modes** carry over. glTFast imports up
  to eight UV sets, but its shaders use only the first two.
- **Skinning:** glTFast takes up to 4 joints per vertex, which is also what Blender's exporter writes by default.
- **Exact meshes:** a mesh marked `exact: true` keeps every source face. A face that repeats another face's vertices
  gets its own copies, so both faces exist in the glTF and are drawn. The map from the added vertices back to the
  source (`extras.spindle_exact_split`) doesn't reach Unity (see Extras).
- **Vertex count:** glTFast's manual doesn't say whether it keeps the file's vertex count and order. If vertex
  indices must line up with source data, check one mesh's vertex count in Unity against the glTF accessor's `count`.
- **Tangents:** Spindle exports none, because Godot generates them. glTFast's manual doesn't say whether it generates
  missing tangents. If normal maps look wrong in Unity, export with tangents:
  `export_gltf(path, export_tangents=True)`.
- **Instancing:** objects that share a mesh share one glTF mesh. glTFast's known issues note that vertex data shared
  between meshes is duplicated on import, which costs memory on large levels.

## Materials

Each Spindle material is a Principled BSDF, exported as glTF metallic-roughness PBR. glTFast supports it on the
Universal, HDRP and Built-In render pipelines.

| Spindle material field | In the glTF | In Unity (glTFast) |
|---|---|---|
| base colour and its texture | `baseColorFactor`, `baseColorTexture` | yes |
| normal texture | `normalTexture` | yes (tangents: see Meshes) |
| emission texture | `emissiveTexture` | yes |
| metallic-roughness texture | `metallicRoughnessTexture` | yes |
| occlusion and other textures | recorded only, in `extras.spindle_textures` | no |
| alpha mode, cutoff, double-sided | `alphaMode`, `alphaCutoff` (`alpha_compare: GREATER` is already folded into the cutoff), `doubleSided` | yes |
| texture UV set, wrap, filter | `texCoord`, the sampler | UV sets 0 and 1; wrap yes; glTFast doesn't tell min and mag filters apart (min wins) |
| depth write, blend, colour scale | `extras.spindle_depth_write`, `spindle_blend`, `spindle_color_scale` | no |

## Textures

- **Formats:** Spindle keeps PNG as PNG and JPEG as JPEG, and glTFast reads both. Spindle writes no WebP, KTX2,
  Draco or meshopt, so no extra Unity packages are needed.
- **Mipmaps** are made only when glTFast's `GenerateMipMaps` import setting is on. Its manual warns that this is slow
  for PNG and JPEG.
- **Colour space:** glTF defines base-colour and emission textures as sRGB and the others as linear. glTFast's
  manual doesn't describe how it handles this.

## Extras

Spindle writes everything glTF has no field for into `extras`. That covers:
- object, mesh and material `properties`;
- per-instance colours;
- the exact-mesh map;
- the material fields above.

Godot keeps extras as metadata. glTFast's manual mentions no support for extras, so plan on losing them in Unity:
- **Per-instance colours:** export them with the object `colors: "copy"` mode. Each coloured object then gets its own
  mesh with the colours as `COLOR_0`, which Unity imports as vertex colours. That costs one mesh per coloured object.
- **Other extras:** if a Unity project needs them, read them from the `.gltf` JSON or the GLB's JSON chunk in its own
  import step. They're plain JSON on each node, mesh and material.

## Checking an export

`tests/glb.py` reads a GLB with the Python standard library: the JSON document, and each accessor's data. Use it to
compare what Spindle wrote with what Unity shows. The Khronos glTF validator is a further check, but it isn't in
nixpkgs, so Spindle's own tests don't run it yet.
