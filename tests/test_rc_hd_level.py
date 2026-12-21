"""rc.level on synthetic HD levels (rc1 and dlhd layouts), plus PSARC and texture checks. No game data."""
import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import rc_fixtures as fx  # noqa: E402
from spindle.core import registry, schema  # noqa: E402
from spindle.formats import rc  # noqa: E402
from spindle.formats.rc import binary, hd, neutral, textures  # noqa: E402


def engine_blob(game="rc1", endian=">", tie_batch_stride=24):
    """A fake HD engine blob: one placed Tie model (two instances), one unplaced, one Shrub, terrain, 3 textures."""
    tie, shrub, terrain_field, tex_field = hd.PROFILES[game]
    b = fx.Blob()

    def p(fmt, *v):
        return struct.pack(endian + fmt, *v)

    # Texture table: two DXT1 4x4 entries and one entry with an unsupported format byte.
    entries = b""
    for i, (off, fmt) in enumerate(((0, 134), (8, 134), (16, 5))):
        entry = bytearray(p("I2xB17xHH", off, fmt, 4, 4) + bytes(36 - 28))
        entry[0x20] = 0xFF if i == 0 else 0
        entries += bytes(entry)
    table = b.put(entries)
    b.data[tex_field:tex_field + 8] = p("II", table, 3)

    # Tie model 0x12: 4 vertices, UVs, indices; batches: tex 0 (tri, degenerate), tex 1 (repeat, tri), special empty.
    verts = b.put(b"".join(p("6f", x, y, 0, 0, 0, 1) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))))
    uvs = b.put(b"".join(p("2f", u, v) for u, v in ((0, 0), (1, 0), (1.25, 1), (-0.25, 0.5))))
    index = b.put(b"".join(p("H", i) for i in (0, 1, 2, 0, 0, 1, 0, 1, 2, 0, 2, 3)))
    rows = [(0, 0, 6, 0x5A), (1, 6, 6, 0x01), (0xFFFFFFFE, 12, 0, 0)]
    if tie_batch_stride == 24:
        batches = b.put(b"".join(p("I4xII7xB", t, s, n, f) for t, s, n, f in rows))
    else:   # the shrub layout on a tie: the must-fail control
        batches = b.put(b"".join(p("IIIB3x", t, s, n, f) for t, s, n, f in rows))
    model = bytearray(64)
    struct.pack_into(endian + "4I4xIH", model, 16, verts, uvs, index, batches, 4, 3)
    struct.pack_into(endian + "H", model, 48, 0x12)
    unplaced = bytearray(64)
    struct.pack_into(endian + "4I4xIH", unplaced, 16, verts, uvs, index, batches, 4, 1)
    struct.pack_into(endian + "H", unplaced, 48, 0x34)
    models = b.put(bytes(model) + bytes(unplaced))
    inst_a = p("16f", 1, 0, 0, 1, 0, 1, 0, 1, 0, 0, 1, 1, 0, 0, 0, 1) + bytes(16) + p("I", 0x12) + bytes(28)
    inst_b = (p("16f", 2, 0, 0, 0.5, 0, 2, 0, 0.5, 0, 0, 2, 0.5, 1000, -1000, 0.5, 1) + bytes(8)
              + bytes([0, 64, 255, 1]) + p("HBB", 0x10FF, 0x80, 0x21) + p("I", 0x12) + bytes(28))
    assert len(inst_a) == len(inst_b) == 112
    instances = b.put(inst_a + inst_b)
    b.data[tie:tie + 16] = p("4I", models, 2, instances, 2)

    # Shrub model 7: 3 vertices, one 16-byte batch with flags 0x0F.
    s_verts = b.put(b"".join(p("6f", x, 0, z, 0, 1, 0) for x, z in ((0, 0), (1, 0), (0, 1))))
    s_uvs = b.put(p("6f", 0, 0, 1, 0, 0, 1))
    s_index = b.put(p("3H", 0, 1, 2))
    s_batches = b.put(p("IIIB3x", 1, 0, 3, 0x0F))
    s_model = bytearray(64)
    struct.pack_into(endian + "4I4xIH", s_model, 16, s_verts, s_uvs, s_index, s_batches, 3, 1)
    struct.pack_into(endian + "H", s_model, 48, 7)
    s_models = b.put(bytes(s_model))
    s_inst = b.put(p("16f", 1, 0, 0, 1, 0, 1, 0, 1, 0, 0, 1, 1, 5, 6, 7, 1) + bytes(16) + p("I", 7) + bytes(28))
    b.data[shrub:shrub + 16] = p("4I", s_models, 1, s_inst, 1)

    # Terrain: one chunk using vertices 2..4 of slot 1 (indices are absolute and rebased by the first vertex).
    t_verts = b.put(b"".join(p("6f4x", x, x, 1, 0, 0, 1) for x in range(5)))
    t_colors = b.put(bytes(range(20)))
    t_uvs = b.put(b"".join(p("2f", x / 4, 0.25) for x in range(5)))
    t_index = b.put(p("6H", 2, 3, 4, 4, 3, 2))
    t_batches = b.put(p("IIIB3x", 0, 0, 6, 0x05))
    t_chunks = b.put(bytes(16) + p("IIHH6xH", t_batches, 1, 2, 3, 1) + bytes(12))
    header = bytearray(72)
    struct.pack_into(endian + "I2xH", header, 0, t_chunks, 1)
    for k, value in enumerate((t_verts, t_colors, t_uvs, t_index)):
        struct.pack_into(endian + "I", header, 8 + 16 * k + 4, value)
    terrain = b.put(bytes(header))
    b.data[terrain_field:terrain_field + 4] = p("I", terrain)
    return b.bytes()


def vram_blob():
    return fx.dxt1_block(1) + fx.dxt1_block(2) + bytes(64)


def write_level(root, engine, vram, number=0):
    folder = os.path.join(root, f"level{number}")
    os.makedirs(folder)
    for name, data in (("engine.ps3", engine), ("vram.ps3", vram)):
        with open(os.path.join(folder, name), "wb") as stream:
            stream.write(data)
    return folder


class HdLevelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = os.path.join(self.tmp.name, "out")

    def read(self, engine, game="rc1", vram=None, **options):
        folder = write_level(os.path.join(self.tmp.name, f"src-{len(os.listdir(self.tmp.name))}"), engine,
                             vram or vram_blob())
        return rc.read_level(folder, {"game": game, "texture_dir": self.out, **options})

    def test_level(self):
        for game in ("rc1", "dlhd"):
            with self.subTest(game=game):
                scene = self.read(engine_blob(game), game)
                schema.validate(scene)
                self.check(scene)
                self.out = os.path.join(self.tmp.name, "out2")

    def check(self, scene):
        self.assertEqual(scene["units"], {"up": "Z", "scale": 1.0})
        root = scene["objects"][0]["properties"]
        meshes = {m["name"]: m for m in scene["meshes"]}
        self.assertEqual(sorted(meshes), ["Shrub_0007", "Terrain_0000", "Tie_0018"])
        tie = meshes["Tie_0018"]
        # Faces keep source order and winding; the repeat under the second batch stays; the degenerate goes aside.
        self.assertEqual(tie["faces"], [[0, 1, 2], [0, 1, 2], [0, 2, 3]])
        first = [m["name"] for m in scene["materials"]].index("Texture_0000_Tie_5a")
        self.assertEqual(tie["properties"]["degenerate"], f"0 0 1 {first} b0@3")
        self.assertTrue(tie["properties"]["source"].startswith("blob=engine record="))
        self.assertFalse([k for k in root if k.startswith(("mesh.", "material."))])
        self.assertEqual(len(set(tie["face_materials"])), 2)
        self.assertEqual(tie["uvs"][0][2], [1.25, 0.0])        # v flipped, out-of-range u kept
        self.assertEqual(tie["uvs"][0][3], [-0.25, 0.5])
        self.assertEqual(tie["normals"][0], [0.0, 0.0, 1.0])
        self.assertEqual(root["rc_unplaced_tie_models"], "52")
        objects = {o["name"]: o for o in scene["objects"]}
        b = objects["Tie_0018_00001"]
        self.assertEqual(b["translation"], [1000.0, -1000.0, 0.5])
        self.assertEqual(b["scale"], [2.0, 2.0, 2.0])
        self.assertEqual(b["properties"]["source_matrix"].split()[3], "0.5")   # w lane kept, not in the transform
        self.assertEqual(b["properties"]["source_instance_tail"][16:24], "0040ff01")
        self.assertEqual(objects["Shrub_0007_00000"]["translation"], [5.0, 6.0, 7.0])
        shrub = objects["Shrub_0007_00000"]["properties"]
        self.assertEqual(shrub["source_matrix_hex"][-8:], "3f800000")                # +0x3C as stored
        self.assertEqual(shrub["rc_shrub_word_3c"], 0x3F800000)
        self.assertEqual(len(b["properties"]["source_matrix_hex"]), 128)
        terrain = meshes["Terrain_0000"]
        self.assertEqual(terrain["faces"], [[0, 1, 2], [2, 1, 0]])          # rebased, both windings kept
        self.assertEqual(terrain["positions"][0], [2.0, 2.0, 1.0])
        self.assertEqual(terrain["colors"][0], [8 / 255, 9 / 255, 10 / 255, 11 / 255])
        self.assertEqual((terrain["color_space"], terrain["color_scale"]), ("linear", 2.0))   # the game's x2, not applied
        self.assertNotIn("color_space", tie)                                                 # no colours
        mats = {m["name"]: m for m in scene["materials"]}
        self.assertEqual(mats["Texture_0000_Tie_5a"]["alpha_mode"], "CLIP")
        # The game's alpha test as the schema states it: GEQUAL with cutoff ref / 255 (glTF and Godot: alpha >= cutoff).
        self.assertEqual(mats["Texture_0000_Tie_5a"]["alpha_cutoff"], 1.0)
        self.assertEqual(mats["Texture_0001_Shrub_0f"]["alpha_cutoff"], 190 / 255)
        for kind, ref in (("Texture_0000_Tie_5a", 0xFF), ("Texture_0001_Shrub_0f", 0xBE)):
            self.assertEqual(mats[kind]["alpha_compare"], "GEQUAL")
            self.assertEqual(round(mats[kind]["alpha_cutoff"] * 255), ref)
            cut = mats[kind]["alpha_cutoff"]
            for byte in (ref - 1, ref):
                self.assertEqual(byte / 255 >= cut, byte >= ref)
        self.assertNotIn("alpha_ref", mats["Texture_0000_Tie_5a"]["properties"])
        self.assertNotIn("alpha_mode", mats["Texture_0000_Terrain_05"])
        # Wrap per axis from the batch flags (GCM 1 WRAP, 2 MIRROR, 3 CLAMP), raw codes in the slot's source.
        (slot,) = mats["Texture_0000_Tie_5a"]["textures"]
        self.assertEqual((slot["role"], slot["wrap_s"], slot["wrap_t"]), ("base_color", "MIRROR", "MIRROR"))
        self.assertEqual(slot["source"], {"wrap_s": 2, "wrap_t": 2})
        self.assertEqual(scene["textures"][slot["texture"]]["name"], "Texture_0000")
        (slot,) = mats["Texture_0001_Shrub_0f"]["textures"]
        self.assertEqual((slot["wrap_s"], slot["wrap_t"], slot["source"]["wrap_t"]), ("CLAMP", "CLAMP", 3))
        self.assertEqual(mats["Texture_0000_Terrain_05"]["textures"][0]["wrap_s"], "REPEAT")
        self.assertEqual(mats["Texture_0000_Tie_5a"]["properties"]["batch_flags"], 0x5A)
        self.assertNotIn("base_color_texture", mats["Texture_0000_Tie_5a"])
        # Depth write from the texture entry's byte +0x20 (0xFF: on), on each material of that texture.
        self.assertIs(mats["Texture_0000_Tie_5a"]["depth_write"], True)
        self.assertIs(mats["Texture_0001_Shrub_0f"]["depth_write"], False)
        self.assertNotIn("texture.Texture_0000.depth_write", root)
        for tex in scene["textures"]:
            self.assertTrue(tex["path"].startswith(self.out))
            with open(tex["path"], "rb") as stream:
                data = stream.read()
            self.assertEqual(data[:4], b"DDS ")
            self.assertEqual(len(data), 128 + 8)

    def test_unsupported_texture_format_is_recorded(self):
        engine = bytearray(engine_blob())
        # Point the Shrub's batch at texture 2 (format byte 5).
        scene = self.read(bytes(engine))
        self.assertNotIn("texture.Texture_0002.unsupported_format", scene["objects"][0]["properties"])
        table, _ = struct.unpack_from(">II", engine, 0x54)
        struct.pack_into(">B", engine, table + 36 + 6, 5)
        scene = self.read(bytes(engine))
        self.assertEqual(scene["objects"][0]["properties"]["texture.Texture_0001.unsupported_format"], 5)
        self.assertNotIn("textures", [m for m in scene["materials"] if "0001" in m["name"]][0])

    def test_wrap_codes(self):
        # Code 0 is no GCM wrap value: read as CLAMP, with the raw code kept in the slot's source.
        slot = hd.texture_slot(3, 0x04)
        self.assertEqual((slot["texture"], slot["wrap_s"], slot["wrap_t"]), (3, "CLAMP", "REPEAT"))
        self.assertEqual(slot["source"], {"wrap_s": 0, "wrap_t": 1})
        self.assertEqual([hd.WRAP[code] for code in range(4)], ["CLAMP", "REPEAT", "MIRROR", "CLAMP"])

    def test_all_degenerate_model_keeps_its_placements(self):
        engine = bytearray(engine_blob())
        models = struct.unpack_from(">I", engine, hd.PROFILES["rc1"][1])[0]
        faces = struct.unpack_from(">I", engine, models + 16 + 8)[0]
        struct.pack_into(">3H", engine, faces, 0, 0, 1)                 # the Shrub's only triangle, now degenerate
        scene = self.read(bytes(engine))
        schema.validate(scene)
        root = scene["objects"][0]["properties"]
        self.assertIs(root["mesh.Shrub_0007.no_faces"], True)      # no schema mesh: its values stay on the root
        self.assertTrue(root["mesh.Shrub_0007.degenerate"].startswith("0 0 1 "))
        self.assertIn("mesh.Shrub_0007.source", root)
        self.assertNotIn("Shrub_0007", [m["name"] for m in scene["meshes"]])
        shrub = {o["name"]: o for o in scene["objects"]}["Shrub_0007_00000"]
        self.assertNotIn("mesh", shrub)
        self.assertIs(shrub["properties"]["rc_no_faces"], True)
        self.assertEqual(shrub["translation"], [5.0, 6.0, 7.0])
        self.assertIn("source_offset", shrub["properties"])
        self.assertEqual(root["rc_count_shrub"], 1)

    def test_shrub_word_3c_kept_as_bytes(self):
        # Shrub instance +0x3C is a u32 (vertex count << 16 | alpha); 0xFFFF0080 is a NaN bit pattern as a float.
        engine = bytearray(engine_blob())
        instances = struct.unpack_from(">I", engine, hd.PROFILES["rc1"][1] + 8)[0]
        struct.pack_into(">I", engine, instances + 0x3C, 0xFFFF0080)
        scene = self.read(bytes(engine))
        schema.validate(scene)
        shrub = {o["name"]: o for o in scene["objects"]}["Shrub_0007_00000"]
        self.assertEqual(shrub["properties"]["source_matrix_hex"][-8:], "ffff0080")
        self.assertEqual(shrub["properties"]["rc_shrub_word_3c"], 0xFFFF0080)
        self.assertEqual(shrub["translation"], [5.0, 6.0, 7.0])

    def test_psarc_source(self):
        engine = engine_blob()
        os.makedirs(os.path.join(self.tmp.name, "arc"))
        for codec in ("zlib", "lzma"):
            path = fx.psarc(os.path.join(self.tmp.name, "arc", f"PS3arc-{codec}.psarc"),
                            [("ps3data/level3/engine.ps3", engine), ("ps3data/level3/vram.ps3", vram_blob())], codec)
            scene = rc.read_level(path, {"game": "rc1", "texture_dir": os.path.join(self.tmp.name, "t-" + codec)})
            self.assertEqual(scene["objects"][0]["properties"]["rc_level"], 3)
            self.assertEqual(len(scene["meshes"]), 3)

    def test_texture_dir_in_or_above_input_is_refused(self):
        dump = os.path.join(self.tmp.name, "src")
        folder = write_level(dump, engine_blob(), vram_blob())
        os.makedirs(os.path.join(self.tmp.name, "arc"))
        arc = fx.psarc(os.path.join(self.tmp.name, "arc", "PS3arc.psarc"),
                       [("ps3data/level0/engine.ps3", engine_blob()), ("ps3data/level0/vram.ps3", vram_blob())])
        # Inside the level, the level itself, the extracted dump holding it, a sibling of the level, any ancestor.
        refused = [(folder, os.path.join(folder, "textures")), (folder, folder), (folder, dump),
                   (folder, os.path.join(dump, "textures")), (folder, self.tmp.name),
                   (arc, os.path.dirname(arc)), (arc, os.path.join(os.path.dirname(arc), "t")), (arc, self.tmp.name)]
        for source_path, bad in refused:
            with self.subTest(source=source_path, texture_dir=bad):
                with self.assertRaisesRegex(ValueError, "texture_dir"):
                    rc.read_level(source_path, {"game": "rc1", "texture_dir": bad})
        self.assertEqual(sorted(os.listdir(folder)), ["engine.ps3", "vram.ps3"])
        self.assertEqual(os.listdir(dump), ["level0"])
        self.assertEqual(os.listdir(os.path.dirname(arc)), ["PS3arc.psarc"])

    def test_two_levels_share_a_texture_dir(self):
        dump = os.path.join(self.tmp.name, "dump")
        out = os.path.join(self.tmp.name, "shared")
        other_vram = fx.dxt1_block(3) + fx.dxt1_block(4) + bytes(64)
        paths = []
        for number, vram in ((0, vram_blob()), (1, other_vram)):
            scene = rc.read_level(write_level(dump, engine_blob(), vram, number), {"game": "rc1", "texture_dir": out})
            paths += [t["path"] for t in scene["textures"]]
        self.assertEqual(len(set(paths)), 4)
        self.assertEqual(sorted(os.path.basename(x) for x in paths),
                         ["rc1_level00_Texture_0000.dds", "rc1_level00_Texture_0001.dds",
                          "rc1_level01_Texture_0000.dds", "rc1_level01_Texture_0001.dds"])
        # Must-fail control: another copy of level 0 with other pixels into the same folder is an error, not a
        # silent overwrite, and it is a ValueError.
        other = write_level(os.path.join(self.tmp.name, "dump2"), engine_blob(), other_vram, 0)
        with self.assertRaisesRegex(ValueError, "already exists"):
            rc.read_level(other, {"game": "rc1", "texture_dir": out})

    def test_default_texture_dir_is_temporary(self):
        folder = write_level(os.path.join(self.tmp.name, "src"), engine_blob(), vram_blob())
        scene = rc.read_level(folder, {"game": "rc1"})
        self.assertNotIn("rc_texture_dir", scene["objects"][0]["properties"])
        out = os.path.dirname(scene["textures"][0]["path"])
        self.assertTrue(os.path.basename(out).startswith("ps3bt-rc-textures-"))
        self.assertFalse(out.startswith(folder))
        for tex in scene["textures"]:
            os.remove(tex["path"])
        os.rmdir(out)

    # Must-fail controls.
    def test_wrong_endianness_fails(self):
        with self.assertRaises(ValueError):
            self.read(engine_blob(endian="<"))

    def test_tie_batches_in_shrub_stride_fail(self):
        with self.assertRaises(ValueError):
            self.read(engine_blob(tie_batch_stride=16))

    def test_truncated_engine_fails(self):
        engine = engine_blob()
        with self.assertRaises(ValueError):
            self.read(engine[:len(engine) - 200])

    def test_bad_game_fails(self):
        with self.assertRaisesRegex(ValueError, "option game"):
            self.read(engine_blob(), game="rc9")


class PartsTest(unittest.TestCase):
    def test_archive_bad_magic_and_short_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = fx.psarc(os.path.join(tmp, "a.psarc"), [("x/zones.dat", b"test" * 512)])
            arc = binary.Archive(path)
            self.assertEqual(arc.entry(1), b"test" * 512)
            self.assertEqual(arc.names, ["x/zones.dat"])
            with open(path, "rb") as s:
                data = s.read()
            with open(path, "wb") as s:
                s.write(data[:-1])
            with self.assertRaisesRegex(ValueError, "Short"):
                arc.entry(1)
            with open(path, "wb") as s:
                s.write(b"PSAX" + data[4:])
            with self.assertRaisesRegex(ValueError, "Unsupported PSARC"):
                binary.Archive(path)

    def test_archive_corrupt_block_is_value_error(self):
        # A damaged compressed block is a malformed source: ValueError (the CLI's exit 2), not zlib.error or
        # lzma.LZMAError, which escaped as a traceback and exit 1.
        raw = bytes(range(256)) * 16
        for codec in ("zlib", "lzma"):
            with self.subTest(codec=codec), tempfile.TemporaryDirectory() as tmp:
                path = fx.psarc(os.path.join(tmp, "a.psarc"), [("x/a.dat", raw)], codec)
                self.assertEqual(binary.Archive(path).entry(1), raw)
                self.assertEqual(fx.corrupt_blocks(path), 1)
                with self.assertRaisesRegex(ValueError, f"^Corrupt PSARC {codec} block"):
                    binary.Archive(path).entry(1)

    def test_archive_reads_across_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = bytes(range(256)) * 300   # 76800 bytes: two blocks
            path = fx.psarc(os.path.join(tmp, "b.psarc"), [("x/a.dat", raw)], "lzma")
            arc = binary.Archive(path)
            self.assertEqual(arc.entry(1, 65535, 2), raw[65535:65537])
            self.assertEqual(arc.entry(1), raw)
            with self.assertRaises(ValueError):
                arc.entry(1, len(raw), 1)

    def test_swizzle_and_formats(self):
        data = b"".join(bytes([255, v, 0, 0]) for v in range(8))
        decoded = textures.swizzled_rgba(data, 0, 5, 4, 2)
        self.assertEqual(list(decoded[0::4]), [0, 1, 4, 5, 2, 3, 6, 7])
        self.assertEqual(textures.swizzled_rgba(b"\xfa\x1c", 0, 3, 1, 1), bytes([170, 17, 204, 255]))
        self.assertEqual(textures.swizzled_rgba(bytes([83, 107]), 0, 11, 1, 1), bytes([83, 107, 0, 255]))
        self.assertEqual(textures.swizzled_rgba(bytes([0xF8, 0]), 0, 4, 1, 1), bytes([255, 0, 0, 255]))
        with self.assertRaises(ValueError):
            textures.swizzled_rgba(data, 0, 5, 3, 2)
        png = textures.png(1, 1, bytes([1, 2, 3, 4]))
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")

    def test_dds_sizes(self):
        dds = textures.compressed_dds(bytes(64), 0, 135, 8, 4)
        self.assertEqual(len(dds), 128 + 32)                     # DXT3: 16-byte blocks
        self.assertEqual(struct.unpack_from("<II", dds, 12), (4, 8))   # height, then width
        with self.assertRaises(ValueError):
            textures.compressed_dds(bytes(64), 0, 137, 4, 4)     # not a DXT code
        with self.assertRaises(ValueError):
            textures.compressed_dds(bytes(8), 0, 136, 4, 4)      # extent past the data

    def test_matrix_helpers(self):
        m = neutral.affine(neutral.rows_from_row_vector((0, 2, 0, 9, -2, 0, 0, 9, 0, 0, 2, 9, 1, 2, 3, 1)))
        t, q, s, exact = neutral.decompose(m)
        self.assertTrue(exact)
        self.assertEqual(t, [1, 2, 3])
        self.assertEqual([round(x, 6) for x in s], [2, 2, 2])
        self.assertEqual([round(x, 6) for x in q], [round(2 ** -0.5, 6), 0, 0, round(2 ** -0.5, 6)])
        inv = neutral.invert_affine(m)
        ident = neutral.matmul(m, inv)
        self.assertTrue(all(abs(ident[r][c] - (r == c)) < 1e-9 for r in range(4) for c in range(4)))
        shear = [[1, 0.5, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        self.assertFalse(neutral.decompose(shear)[3])


class RegistrationTest(unittest.TestCase):
    def test_registers(self):
        reg = registry.Registry()
        rc.register_readers(reg)
        self.assertIn("rc.level", [r.id for r in reg.all()])
        loaded = registry.load_formats(target=registry.Registry())
        self.assertIn("rc", loaded)


if __name__ == "__main__":
    unittest.main()
