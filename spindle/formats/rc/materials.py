"""Materials of the later profiles from IGHW shader records, as neutral-scene materials and textures.

Adapted from rc-blender (commit 7854bda, materials.py: bindings, build_materials). rc-blender built node graphs;
here the schema's fields carry what they can (diffuse texture, alpha mode) and the rest is recorded raw in the
material's properties (texture values on the root object) until the schema has fields for it.
"""
from . import neutral
from .binary import read

ROLES = ("Diffuse", "Normal", "Packed", "Detail", "Effect A", "Effect B")
# Only the diffuse slot is connected (base colour). The others are recorded slots ("other"): the normal map's channels
# are not a standard tangent map and the packed map's red is gloss, which no connected role expresses.


def bindings(resource, p, old):
    """(offset of the flags/mode bytes, [texture key or None per slot])."""
    if old:
        return 16, [i if i not in (0, 0xFFFFFFFF) else None for i in read(resource.data, p, "4I")]
    if 0x5D00 not in resource.sections:
        return 32, [None] * 6
    base, _, width = resource.sections[0x5D00]
    count = {48: 4, 64: 6}.get(width)
    if count is None:
        raise ValueError(f"Unknown texture binding width {width}")
    indices = read(resource.data, p, f"{count}i")
    ids = read(resource.data, base + 16, f"{count}I")
    return (32 if count == 6 else 16), [uid if idx >= 0 else None for uid, idx in zip(ids, indices)]


def role_key(i):
    return "texture_id" if i == 0 else ROLES[i].lower().replace(" ", "_") + "_id"


class LaterMaterials:
    def __init__(self, scene, root, folder, level):
        self.scene, self.props, self.folder, self.level = scene, root["properties"], folder, level
        self.materials, self.images = {}, {}

    def load(self, tex, data):
        key = (tex, data)
        if key not in self.images:
            pixels = self.level.image(tex)
            if pixels is None:
                return None
            kind, payload = pixels
            name = f"T_{tex:08x}_{'data' if data else 'color'}"
            path = self.folder.write(f"{name}.{kind}", payload)
            self.scene["textures"].append({"name": name, "path": path, "colorspace": "Non-Color" if data else "sRGB"})
            self.props[f"texture.{name}.format"] = self.level.textures[tex][2]
            self.props[f"texture.{name}.streamed_mip"] = tex in self.level.high_used
            self.images[key] = len(self.scene["textures"]) - 1
        return self.images[key]

    def get(self, uid):
        if uid in self.materials:
            return self.materials[uid]
        props = {"shader_id": f"{uid:x}"}
        mat = {"name": f"Shader_{uid:08x}", "base_color": [1.0, 1.0, 1.0, 1.0], "properties": props}
        if uid not in self.level.shaders:
            # rc-blender stopped here with a KeyError; the material is kept as a plain placeholder instead.
            props["missing_shader"] = True
            return self._add(uid, mat)
        shader, offset_p = self.level.shaders[uid]
        offset, slots = bindings(shader, offset_p, self.level.old)
        flags, mode = read(shader.data, offset_p + offset, "2B")
        props["render_mode"] = mode
        props["shader_flags"] = flags
        props["source_shader_record"] = neutral.hexbytes(shader.data[offset_p:offset_p + 128])
        if offset == 32:
            props["program_id"] = f"{read(shader.data, offset_p + 72, 'Q')[0]:016x}"
        if self.level.game == "tods":
            # Decoded shader constants, ported from Insomniac_Blender (tod_level.py); recorded, not composited.
            from .tod_level import shader_constants
            props.update(shader_constants(shader.data, offset_p))
        maps, sources = {}, {}
        for i, tex in enumerate(slots):
            key = role_key(i)
            props[key] = f"{tex:x}" if tex is not None else "none"
            if tex not in self.level.textures:
                if i == 0:
                    props["missing_local_texture"] = True
                elif tex is not None:
                    props["missing_" + key] = True
                continue
            image = self.load(tex, i != 0)
            if image is None:
                props["unsupported_format" if not i else "unsupported_" + key] = self.level.textures[tex][2]
                continue
            maps[i] = image
            sources[i] = {"slot": i, "texture_key": f"{tex:x}"}
        if 0 in maps:
            # rc-blender's reading of the render mode byte, which blend.raw keeps.
            if mode in (1, 3, 6):
                mat["alpha_mode"] = "BLEND"
                mat["blend"] = {"mode": "ALPHA", "raw": {"render_mode": mode}}
            elif mode in (4, 5):
                mat["alpha_mode"], mat["alpha_cutoff"] = "CLIP", 0.5
            elif mode == 2:
                # Additive: colour times alpha added over what is behind.
                mat["alpha_mode"] = "BLEND"
                mat["blend"] = {"mode": "ADD", "src": "SRC_ALPHA", "dst": "ONE", "equation": "ADD",
                                "raw": {"render_mode": mode}}
        if 1 in maps and flags & 8 and self.level.textures[slots[1]][2] in (8, 11):
            # TODO(schema): normal map encoding. Not a connected normal slot: the channels are not a standard map.
            x = "alpha" if self.level.textures[slots[1]][2] == 8 else "red"
            sources[1]["normal_encoding"] = (f"tangent normal: x = {x}, y = 1 - green, "
                                             "z = 0.5 + sqrt(max(0, 0.25 - (x - 0.5)^2 - (green - 0.5)^2))")
        if 3 in maps and "tod_detail_tiling" in props:
            sources[3]["uv_tiling"] = props["tod_detail_tiling"]
        if 2 in maps and flags & 4 and offset == 32:
            # TODO(schema): roughness texture. The four later profiles with six slots use packed red as gloss.
            sources[2]["roughness_from"] = "1 - packed red"
        if maps:
            # No wrap is known for these slots: the default REPEAT, as rc-blender's image nodes had.
            mat["textures"] = [{"texture": image, "role": "base_color" if i == 0 else "other", "uv": 0,
                                "name": ROLES[i], "source": sources[i]} for i, image in sorted(maps.items())]
        return self._add(uid, mat)

    def _add(self, uid, mat):
        self.scene["materials"].append(mat)
        self.materials[uid] = len(self.scene["materials"]) - 1
        return self.materials[uid]
