"""rc.level on synthetic later-profile level caches: the yard layout (qfb) and the asset-lookup layout (a4o)."""
import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import rc_fixtures as fx  # noqa: E402
from rc_fixtures import pack, packs  # noqa: E402
from spindle.core import schema  # noqa: E402
from spindle.formats import rc  # noqa: E402
from spindle.formats.rc import ighw, materials  # noqa: E402

# Shared vertex data: a quad for Ties (20-byte vertices) and a triangle pair for terrain (24-byte vertices).
TIE_VERTS = [(0, 0, 0, 16384, 0.0, 0.0), (256, 0, 0, -8192, 1.0, 0.0), (256, 256, 0, 0, 1.0, 1.0),
             (0, 256, 0, 32767, 0.0, 1.0)]
TIE_INDEX = (0, 1, 2, 0, 2, 3, 0, 1, 2, 1, 1, 2)          # a repeat and a degenerate
TERRAIN_VERTS = [(0, 0, 0, 0, 0.0, 0.5), (512, 0, 0, 0, 0.5, 0.5), (0, 0, 512, 0, 0.0, 0.0)]


def tie_vertices():
    return b"".join(pack("4h2e8x", *v) for v in TIE_VERTS)


def terrain_vertices():
    return b"".join(pack("4h2e12x", *v) for v in TERRAIN_VERTS)


def matrix(t, s=1.0):
    return pack("16f", s, 0, 0, 0, 0, s, 0, 0, 0, 0, s, 0, *t, 1)


def textures_dat():
    return fx.dxt1_block(3) + bytes(8) + bytes(range(16)) + fx.dxt1_block(4) * 2


def shader_record(slots, flags, mode, old):
    if old:
        rec = pack("4I", *slots) + bytes([flags, mode])
    else:
        rec = pack("6i", *slots) + bytes(8) + bytes([flags, mode]) + bytes(38) + pack("Q", 0x1122334455667788)
    return rec + bytes(128 - len(rec))


def qfb_main(endian_ok=True):
    """main.dat for the yard layout: textures, shaders, a Tie, two placements and one terrain row."""
    def build(at):
        tex = at(0x5200)
        shaders = (shader_record((tex, tex + 36, 0, 0xFFFFFFFF), 8, 4, True)
                   + shader_record((tex + 36, 0, 0, 0), 0, 1, True))
        parts = pack("IH2xH6xI20xH22x", 0, 0, 4, 12, 0)   # index 0, first 0, nv 4, ni 12, shader 0 at +40
        tie_row = pack("I11xB4xI8x3f", at(0x3410), 1, 0, 2.0, 2.0, 2.0) + bytes(20)
        place = [matrix((10, 0, -5)) + bytes(16) + pack("I", at(0x3400)) + bytes(44),
                 matrix((0, 3, 0), 0.5) + bytes(16) + pack("I", at(0x3400)) + bytes(44)]
        terrain = bytes(64) + pack("IIHH4xH", 12, 80, 3, 3, 1) + bytes(14) + pack("3f", 256, 512, 768) + bytes(20)
        return [(0x5200, pack("I2xB17xHH", 0, 6, 4, 4) + bytes(8) + pack("I2xB17xHH", 16, 5, 2, 2) + bytes(8), 2, 36),
                (0x5000, shaders, 2, 128), (0x3400, tie_row, 1, 64), (0x3410, parts, 1, 64),
                (0x9240, b"".join(place), 2, 128), (0x6200, terrain, 1, 128)]
    data, _ = fx.ighw_with(build)
    return data


def qfb_vertices():
    verts = tie_vertices() + terrain_vertices()
    index = packs("H", [(i,) for i in TIE_INDEX]) + pack("3H", 0, 1, 2)
    data, _ = fx.ighw([(0x9000, verts, 1, len(verts)), (0x9100, index, 1, len(index))])
    return data


def a4o_files(game="a4o", degenerate=False):
    """The asset-lookup layout: assetlookup, zones, ties, shaders and textures files.

    degenerate: every Tie and terrain triangle repeats a vertex (no schema faces at all).
    """
    def zone(at):
        terrain = bytes(64) + pack("IIHH4xH", 0, 0, 3, 3, 0) + bytes(30) + pack("3f", -256, 0, 256) + bytes(4)
        verts, index = terrain_vertices(), pack("3H", *((1, 1, 0) if degenerate else (2, 1, 0)))
        return [(0x7200, pack("Q", 0x7001), 1, 8), (0x7240, matrix((1, 2, 3)) + bytes(16) + pack("I", 0) + bytes(44),
                                                    1, 128),
                (0x71A0, pack("Q", 0x500), 1, 8), (0x6200, terrain, 1, 128), (0x6000, verts, 1, len(verts)),
                (0x6100, index, 1, len(index))]

    def tie(at):
        if game == "acit":   # the shader selector byte is +33 in acit, +38 elsewhere; the other byte stays 0
            part = pack("IH2xH6xI", 0, 0, 4, 12) + bytes(13) + bytes([1]) + bytes(30)
        else:
            part = pack("IH2xH6xI", 0, 0, 4, 12) + bytes(18) + bytes([1]) + bytes(25)
        assert len(part) == 64
        verts, index = tie_vertices(), packs("H", [(i,) for i in ((0, 0, 1) * 4 if degenerate else TIE_INDEX)])
        head = pack("I11xB4xI8x3f", at(0x3410), 1, 0, 1.0, 1.0, 1.0) + bytes(20)
        return [(0x3400, head, 1, 64), (0x3410, part, 1, 64),
                (0x5600, pack("2Q", 0x500, 0x501), 2, 8), (0x3000, verts, 1, len(verts)),
                (0x3200, index, 1, len(index))]

    zones, _ = fx.ighw_with(zone)
    ties, _ = fx.ighw_with(tie)
    s0, _ = fx.ighw([(0x5000, shader_record((0, 1, 2, -1, -1, -1), 12, 5, False), 1, 128),
                     (0x5D00, bytes(16) + pack("6I", 0x9001, 0x9003, 0x9002, 0, 0, 0) + bytes(24), 1, 64)])
    s1, _ = fx.ighw([(0x5000, shader_record((0, -1, -1, -1, -1, -1), 0, 2, False), 1, 128),
                     (0x5D00, bytes(16) + pack("6I", 0x9002, 0, 0, 0, 0, 0) + bytes(24), 1, 64)])
    shaders = s0 + bytes(-len(s0) % 16) + s1
    refs = {
        0x1DA00: pack("QII", 0x2A, 0, len(zones)),
        0x1D300: pack("QII", 0x7001, 0, len(ties)),
        0x1D100: pack("QII", 0x500, 0, len(s0)) + pack("QII", 0x501, len(s0) + (-len(s0) % 16), len(s1)),
        0x1D180: pack("QII", 0x9001, 0, 8) + pack("QII", 0x9002, 16, 16) + pack("QII", 0x9003, 32, 16),
    }
    lookup, _ = fx.ighw([(k, v, 1, len(v)) for k, v in refs.items()] + [(0x1D140, bytes([6, 0, 2, 2, 5, 0, 1, 1,
                                                                                         8, 0, 2, 2]), 3, 4)])
    return [("levels/x/assetlookup.dat", lookup), ("levels/x/zones.dat", zones), ("levels/x/ties.dat", ties),
            ("levels/x/shaders.dat", shaders), ("levels/x/textures.dat", textures_dat())]


class LaterLevelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def archive(self, entries, name):
        folder = os.path.join(self.tmp.name, name)
        os.makedirs(folder)
        return fx.psarc(os.path.join(folder, "level_cached.psarc"), entries)

    def read(self, path, game):
        out = os.path.join(self.tmp.name, f"tex-{game}-{len(os.listdir(self.tmp.name))}")
        return rc.read_level(path, {"game": game, "texture_dir": out}), out

    def test_yard_layout(self):
        path = self.archive([("lv/main.dat", qfb_main()), ("lv/vertices.dat", qfb_vertices()),
                             ("lv/textures.dat", textures_dat())], "prologue")
        scene, out = self.read(path, "qfb")
        schema.validate(scene)
        self.assertEqual(scene["units"], {"up": "Y", "scale": 0.9144})
        root = scene["objects"][0]["properties"]
        objects = {o["name"]: o for o in scene["objects"]}
        tie = scene["meshes"][objects["Tie_0_00000"]["mesh"]]
        self.assertIs(objects["Tie_0_00000"]["mesh"], objects["Tie_0_00001"]["mesh"])   # instanced
        self.assertEqual(tie["faces"], [[0, 1, 2], [0, 2, 3], [0, 1, 2]])
        self.assertIn("1 1 2", tie["properties"]["degenerate"])
        self.assertTrue(tie["properties"]["source"].startswith("p0: v="))
        self.assertFalse([k for k in root if k.startswith(("mesh.", "material."))])
        self.assertEqual(tie["positions"][1], [512.0, 0.0, 0.0])            # int16 x Tie scale 2, source units
        self.assertEqual(tie["uvs"][0][2], [1.0, 0.0])
        self.assertEqual(tie["colors"][0], [1.0, 1.0, 1.0, 1.0])            # |16384| / 16384
        self.assertEqual(tie["colors"][1][0], 0.5)
        self.assertEqual(tie["color_space"], "linear")
        self.assertNotIn("color_scale", tie)                                # BakedLight: no known scale
        self.assertEqual(objects["Tie_0_00000"]["translation"], [10.0, 0.0, -5.0])
        self.assertEqual(objects["Tie_0_00001"]["scale"], [0.5, 0.5, 0.5])
        self.assertEqual(objects["Tie_0_00000"]["properties"]["source_matrix_hex"][-8:], "3f800000")
        terrain = objects["Terrain_0_00000"]
        self.assertEqual(terrain["translation"], [1.0, 2.0, 3.0])            # pos / 256
        self.assertEqual(scene["meshes"][terrain["mesh"]]["positions"][1], [2.0, 0.0, 0.0])
        mats = {m["name"]: m for m in scene["materials"]}
        self.assertEqual(mats["Shader_00000000"]["alpha_mode"], "CLIP")
        props = mats["Shader_00000000"]["properties"]
        self.assertEqual(props["render_mode"], 4)
        names = {t["name"]: t for t in scene["textures"]}
        self.assertTrue(names["T_" + props["texture_id"].zfill(8) + "_color"]["path"].endswith(".dds"))
        diffuse = mats["Shader_00000000"]["textures"][0]
        self.assertEqual((diffuse["role"], diffuse["name"]), ("base_color", "Diffuse"))
        self.assertEqual(scene["textures"][diffuse["texture"]]["name"], "T_" + props["texture_id"].zfill(8) + "_color")
        self.assertEqual(diffuse["source"], {"slot": 0, "texture_key": props["texture_id"]})
        data = [t for t in scene["textures"] if t["name"].endswith("_data")][0]
        self.assertEqual(data["colorspace"], "Non-Color")
        self.assertTrue(data["path"].endswith(".png") and data["path"].startswith(out))

    def test_lookup_layout(self):
        for game in ("a4o", "acit"):
            with self.subTest(game=game):
                path = self.archive(a4o_files(game), f"crumbler-{game}")
                scene, _ = self.read(path, game)
                schema.validate(scene)
                self.assertEqual(scene["units"]["scale"], 1.0)
                root = scene["objects"][0]["properties"]
                objects = {o["name"]: o for o in scene["objects"]}
                tie = objects["Tie_2a_00000"]
                self.assertEqual(tie["translation"], [1.0, 2.0, 3.0])
                self.assertEqual(tie["properties"]["model_id"], "7001")
                mesh = scene["meshes"][tie["mesh"]]
                self.assertEqual({scene["materials"][m]["name"] for m in mesh["face_materials"]}, {"Shader_00000501"})
                terrain = scene["meshes"][objects["Terrain_2a_00000"]["mesh"]]
                self.assertEqual(terrain["faces"], [[2, 1, 0]])               # source winding kept
                mats = {m["name"]: m for m in scene["materials"]}
                self.assertEqual(mats["Shader_00000500"]["alpha_mode"], "CLIP")
                props = mats["Shader_00000500"]["properties"]
                slots = {slot["name"]: slot for slot in mats["Shader_00000500"]["textures"]}
                self.assertEqual(slots["Diffuse"]["role"], "base_color")
                # Recorded, not connected: the normal channels are not a standard map; packed red is gloss.
                self.assertEqual((slots["Normal"]["role"], slots["Packed"]["role"]), ("other", "other"))
                self.assertIn("x = alpha", slots["Normal"]["source"]["normal_encoding"])
                self.assertEqual(slots["Packed"]["source"]["roughness_from"], "1 - packed red")
                self.assertEqual(slots["Normal"]["source"]["texture_key"], props["normal_id"])
                self.assertEqual(props["program_id"], "1122334455667788")
                self.assertNotIn("normal_texture", mats["Shader_00000500"])
                self.assertEqual(mats["Shader_00000501"]["blend"], {"mode": "ADD", "src": "SRC_ALPHA", "dst": "ONE",
                                                                   "equation": "ADD", "raw": {"render_mode": 2}})
                self.assertNotIn("additive", mats["Shader_00000501"]["properties"])
                self.assertFalse([k for k in root if k.startswith(("mesh.", "material."))])
                self.assertEqual(mats["Shader_00000501"]["alpha_mode"], "BLEND")

    def test_all_degenerate_geometry_keeps_its_placements(self):
        path = self.archive(a4o_files(degenerate=True), "all-degenerate")
        scene, _ = self.read(path, "a4o")
        schema.validate(scene)
        self.assertEqual(scene["meshes"], [])
        root = scene["objects"][0]["properties"]
        self.assertIs(root["mesh.Tie_7001.no_faces"], True)
        self.assertIs(root["mesh.Terrain_2a_0.no_faces"], True)
        self.assertEqual(len(root["mesh.Tie_7001.degenerate"].split(";")), 4)
        objects = {o["name"]: o for o in scene["objects"]}
        tie, terrain = objects["Tie_2a_00000"], objects["Terrain_2a_00000"]
        self.assertNotIn("mesh", tie)
        self.assertIs(tie["properties"]["rc_no_faces"], True)
        self.assertEqual(tie["translation"], [1.0, 2.0, 3.0])
        self.assertEqual(tie["properties"]["source_matrix"].split()[12:15], ["1", "2", "3"])
        self.assertNotIn("mesh", terrain)
        self.assertEqual(terrain["translation"], [-1.0, 0.0, 1.0])

    def test_bindings(self):
        data = bytearray(192)
        r = type("R", (), {"data": data, "sections": {0x5D00: (128, 1, 64)}})()
        struct.pack_into(">6i", data, 0, 0, -1, 1, 2, -1, 3)
        struct.pack_into(">6I", data, 144, 5, 6, 7, 8, 9, 10)
        self.assertEqual(materials.bindings(r, 0, False), (32, [5, None, 7, 8, None, 10]))
        struct.pack_into(">4I", data, 0, 20, 0, 40, 0xFFFFFFFF)
        self.assertEqual(materials.bindings(r, 0, True), (16, [20, None, 40, None]))

    # Must-fail controls.
    def test_bad_magic_fails(self):
        main = bytearray(qfb_main())
        main[:4] = b"IGHX"
        path = self.archive([("lv/main.dat", bytes(main)), ("lv/vertices.dat", qfb_vertices()),
                             ("lv/textures.dat", textures_dat())], "bad-magic")
        with self.assertRaisesRegex(ValueError, "IGHW"):
            self.read(path, "qfb")

    def test_little_endian_resource_fails(self):
        main = bytearray(qfb_main())
        struct.pack_into("<I", main, 4, 65537)
        path = self.archive([("lv/main.dat", bytes(main)), ("lv/vertices.dat", qfb_vertices()),
                             ("lv/textures.dat", textures_dat())], "le")
        with self.assertRaisesRegex(ValueError, "big-endian"):
            self.read(path, "qfb")

    def test_section_outside_resource_fails(self):
        with self.assertRaisesRegex(ValueError, "outside resource"):
            ighw.Resource(struct.pack(">4sII20x4I", b"IGHW", 65537, 1, 0x6200, 48, 1, 128))

    def test_tie_stride_as_terrain_fails(self):
        verts = tie_vertices()
        buf = ighw.Resource(fx.ighw([(0x6000, verts, 1, len(verts)), (0x6100, pack("3H", 0, 1, 2), 1, 6)])[0])
        self.assertEqual(len(ighw.part(buf, False, 0, 0, 3, 3, 24, (1, 1, 1), 0)[0]), 3)
        with self.assertRaisesRegex(ValueError, "Bad mesh ranges"):
            ighw.part(buf, False, 0, 0, 4, 3, 24, (1, 1, 1), 0)    # 4 x 24 > the 80 bytes of 20-byte vertices

    def test_missing_entry_fails(self):
        path = self.archive([("lv/main.dat", qfb_main()), ("lv/textures.dat", textures_dat())], "no-vertices")
        with self.assertRaisesRegex(ValueError, "vertices.dat"):
            self.read(path, "qfb")


if __name__ == "__main__":
    unittest.main()
