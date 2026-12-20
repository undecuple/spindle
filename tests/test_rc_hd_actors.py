"""rc.hd_actor on synthetic HD Moby models: engine-resident, Moby load packs and mission packs (rc1 and dlhd)."""
import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import rc_fixtures as fx  # noqa: E402
from rc_fixtures import pack  # noqa: E402
from test_rc_hd_level import engine_blob, vram_blob, write_level  # noqa: E402
from spindle.core import schema  # noqa: E402
from spindle.formats import rc  # noqa: E402
from spindle.formats.rc import hd_actors  # noqa: E402

CHAIN = [(None, (0, 0, 0)), (0, (0, 0, 1)), (1, (0, 0, 2))]
# Vertex 1: weights summing to 100, not 255, with a first weight of 0 (the job's w0 = 0 fix-up case).
SKINNED = [((0, 0, 0), (255, 0, 0, 0), (0, 0, 0, 0)), ((1, 0, 0), (0, 100, 0, 0), (0, 1, 0, 0)),
           ((0, 1, 0), (100, 100, 55, 0), (0, 1, 2, 0)), ((1, 1, 0), (0, 0, 0, 0), (0, 0, 0, 0))]
RIGID = [((0, 0, 0), (255, 0, 0, 0), (0, 0, 0, 0)), ((2, 0, 0), (255, 0, 0, 0), (0, 0, 0, 0)),
         ((0, 2, 0), (255, 0, 0, 0), (0, 0, 0, 0))]


def model(bones, vertices, batches, indices, scale=512.0, dl=False):
    """One Moby with offsets relative to its start: header, mesh header, vertices, indices, batches, binds, tree."""
    head, mesh = 48, 48
    verts = b"".join(pack("8f8B", *p, 0, 0, 1, p[0] / 2, p[1] / 2, *w, *k) for p, w, k in vertices)
    index = pack(f"{len(indices)}H", *indices)
    table = b"".join(pack("IIIB3x", *row) for row in batches)
    v = head + mesh
    i = v + len(verts)
    i_end = i + len(index) + (-len(index) % 16)
    t = i_end
    m = t + len(table)
    width = 48 if dl else 64
    binds = b""
    tree = b""
    for j, (parent, (x, y, z)) in enumerate(bones):
        inverse = [-x * 1024 / scale, -y * 1024 / scale, -z * 1024 / scale]
        if dl:
            binds += pack("12f", 1, 0, 0, inverse[0], 0, 1, 0, inverse[1], 0, 0, 1, inverse[2])
            tree += bytes(15) + bytes([(parent or 0) | (0x80 if j == 1 else 0)])   # bone 1: bit 7 set, not a parent bit
        else:
            binds += pack("16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, *inverse, 1)
            tree += bytes(14) + pack("H", 64 * (parent or 0))
    h = m + len(bones) * width
    header = bytearray(head)
    struct.pack_into(">I4xBB10xII8xf", header, 0, head, len(bones), 0, m, h, scale)
    mesh_head = pack("I4xI4xIIHHH", len(batches), t, v, i, len(vertices), 0, 0) + bytes(mesh - 30)
    blob = bytes(header) + mesh_head + verts + index + bytes(-len(index) % 16) + table + binds + tree
    if not bones:
        blob += bytes(16)   # the bind pointer must be non-zero and inside the model even with no bones
    return blob


def skinned(dl=False):
    return model(CHAIN, SKINNED, [(0, 0, 6, 0x05), (0x80000001, 6, 3, 0x0A)], (0, 1, 2, 0, 0, 1, 0, 2, 3), dl=dl)


def rigid():
    return model([], RIGID, [(1, 0, 3, 0)], (0, 1, 2))


def bad(dl=False):
    return model(CHAIN, [((0, 0, 0), (255, 0, 0, 0), (3, 0, 0, 0))] * 3, [(0, 0, 3, 0)], (0, 1, 2), dl=dl)


def with_resident(engine, models):
    """engine plus a resident model table at header +0: count, then (id, offset) rows."""
    b = fx.Blob()
    b.data = bytearray(engine)
    rows = [(ident, b.put(blob)) for ident, blob in models]
    table = b.put(pack("I", len(rows)) + b"".join(pack("II", *row) for row in rows))
    b.pack(0, "I", table)
    return b.bytes()


def moby_pack(models, mission=False):
    """A mobyloadN pack (rows base, uid, flag; textures inside) or a mission pack (rows uid, base; .vram beside)."""
    b = fx.Blob(header=16 + 16 * len(models))
    rows = [(ident, b.put(blob)) for ident, blob in models]
    textures = b.put(pack("I2xB17xHH", 0, 134, 4, 4) + bytes(4) + b"\xff" + bytes(3))   # depth write on
    vram = b.put(fx.dxt1_block(9))
    b.pack(0, "4I", len(rows), 1, textures, vram)
    for j, (ident, base) in enumerate(rows):
        if mission:
            b.pack(16 + 8 * j, "2I", ident, base)
        else:
            b.pack(16 + 12 * j, "3I", base, ident, 1)
    return b.bytes()


class HdActorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.n = 0

    def level(self, engine, extra=(), game="rc1"):
        self.n += 1
        folder = write_level(os.path.join(self.tmp.name, f"src{self.n}"), engine, vram_blob())
        for name, data in extra:
            with open(os.path.join(folder, name), "wb") as stream:
                stream.write(data)
        return folder

    def read(self, folder, game="rc1", **options):
        return rc.read_hd_actor(folder, {"game": game, "texture_dir": os.path.join(self.tmp.name, f"t{self.n}"),
                                         **options})

    def test_resident(self):
        for game in ("rc1", "dlhd"):
            with self.subTest(game=game):
                dl = game == "dlhd"
                engine = with_resident(engine_blob(game), [(5, skinned(dl)), (6, rigid()), (7, bad(dl))])
                scene = self.read(self.level(engine), game)
                schema.validate(scene)
                root = scene["objects"][0]["properties"]
                self.assertIn("bone count", root["actor.Actor_7.skipped"])
                objects = {o["name"]: o for o in scene["objects"]}
                self.assertEqual(objects["Actor_5_skin"]["armature"], 1)
                self.assertIs(objects["Actor_6_skin"]["properties"]["rigid_actor"], True)
                skel = scene["skeletons"][0]
                self.assertEqual([b["parent"] for b in skel["bones"]], [None, 0, 1])
                self.assertEqual([round(b["matrix"][2][3], 6) for b in skel["bones"]], [0, 1, 2])
                mesh = scene["meshes"][objects["Actor_5_skin"]["mesh"]]
                self.assertEqual(mesh["faces"], [[0, 1, 2], [0, 2, 3]])
                self.assertEqual(mesh["properties"]["degenerate"].split()[:3], ["0", "0", "1"])
                self.assertEqual(mesh["positions"][1], [512.0, 0.0, 0.0])          # x scale, as rc-blender
                self.assertEqual(mesh["skin"]["weights"][2], [100 / 255, 100 / 255, 55 / 255])
                # Raw byte/255, not renormalised to 1.0, and the w0 = 0 fix-up recorded, not applied.
                self.assertEqual(mesh["skin"]["joints"][1], [1])
                self.assertEqual(mesh["skin"]["weights"][1], [100 / 255])
                self.assertIs(mesh["skin"]["normalize"], False)
                self.assertEqual(mesh["properties"]["w0_zero_vertices"], "1 3")
                self.assertNotIn("w0_zero_vertices", scene["meshes"][objects["Actor_6_skin"]["mesh"]]["properties"])
                self.assertEqual(mesh["skin"]["joints"][3], [])                     # no weights, no fix-up
                self.assertEqual(mesh["uvs"][0][1], [0.5, 1.0])
                mats = {m["name"]: m for m in scene["materials"]}
                self.assertEqual(mats["Texture_0000_Moby_05"]["alpha_mode"], "BLEND")
                self.assertEqual(mats["Texture_0000_Moby_05"]["blend"],
                                 {"mode": "ALPHA", "src": "SRC_ALPHA", "dst": "ONE_MINUS_SRC_ALPHA"})
                self.assertNotIn("depth_write", mats["Special_-2147483647_Moby_0a"])     # no texture entry
                self.assertIn("Special_-2147483647_Moby_0a", mats)
                self.assertEqual(mesh["properties"]["uvless_vertices"], 0)
                self.assertEqual(mats["Texture_0000_Moby_05"]["properties"]["draw_kind"], "Moby")
                self.assertFalse([k for k in root if k.startswith(("mesh.", "material."))])
                rig = objects["Actor_5"]["properties"]
                self.assertEqual(len(rig["rc_bind_matrices"].split()), 3 * (12 if dl else 16))
                tree = rig["rc_hierarchy_records"].split()
                self.assertEqual([len(r) for r in tree], [32, 32, 32])
                self.assertEqual(tree[1][-2:] if dl else tree[2][-4:], "80" if dl else "0040")

    def test_packs(self):
        engine = engine_blob()
        folder = self.level(engine, [("mobyload2.ps3", moby_pack([(11, skinned()), (12, rigid())])),
                                     ("gameplay_mission_classes[1].ps3", moby_pack([(11, skinned())], True)),
                                     ("gameplay_mission_classes[1].vram", fx.dxt1_block(9))])
        scene = self.read(folder, pack="mobyload2", id="11")
        schema.validate(scene)
        self.assertEqual([o["name"] for o in scene["objects"]][1:], ["mobyload2_Actor_11", "mobyload2_Actor_11_skin"])
        self.assertTrue(scene["textures"][0]["name"].startswith("mobyload2_Texture_0000"))
        root = scene["objects"][0]["properties"]
        self.assertEqual(root["texture.mobyload2_Texture_0000.format"], 134)
        (mat,) = [m for m in scene["materials"] if m["name"].startswith("mobyload2_Texture_0000")]
        self.assertIs(mat["depth_write"], True)
        self.assertEqual(root["texture.mobyload2_Texture_0000.entry"][-8:], "ff000000")
        self.assertTrue(root["texture.mobyload2_Texture_0000.source"].startswith("mobyload2 entry="))
        mission = self.read(folder, pack="gameplay_mission_classes[1]")
        names = [o["name"] for o in mission["objects"]]
        self.assertIn("gameplay_mission_classes_1_Actor_11_b3", names)

    def test_uvless_group_is_a_todo(self):
        blob = bytearray(skinned())
        struct.pack_into(">H", blob, 48 + 26, 2)                    # two 32-byte UV-less vertices follow
        struct.pack_into(">H", blob, 96 + 4 * 40 + 16, 5)          # the last index now points into that group
        scene_error = None
        try:
            self.read(self.level(with_resident(engine_blob(), [(5, bytes(blob))])))
        except ValueError as error:
            scene_error = str(error)
        self.assertIn("No Moby model", scene_error)
        engine = with_resident(engine_blob(), [(5, bytes(blob)), (6, rigid())])
        root = self.read(self.level(engine))["objects"][0]["properties"]
        self.assertIn("UV-less", root["actor.Actor_5.skipped"])

    # Must-fail controls.
    def test_wrong_bind_stride_fails(self):
        engine = with_resident(engine_blob("dlhd"), [(5, skinned(dl=False))])   # 64-byte binds read as dlhd's 48
        with self.assertRaisesRegex(ValueError, "No Moby model"):
            self.read(self.level(engine, game="dlhd"), "dlhd")

    def test_unknown_pack_fails(self):
        with self.assertRaisesRegex(ValueError, "No pack"):
            self.read(self.level(engine_blob()), pack="mobyload9")

    def test_truncated_model_fails(self):
        engine = with_resident(engine_blob(), [(5, skinned())])
        with self.assertRaises(ValueError):
            self.read(self.level(engine[:-40]))

    def test_dlhd_hierarchy_past_the_end_is_skipped(self):
        # Model 7's binds end at the blob end, so its hierarchy bytes are past it: skipped, not a crash.
        engine = bytearray(with_resident(engine_blob("dlhd"), [(5, skinned(True)), (7, skinned(True))]))
        table = struct.unpack_from(">I", engine, 0)[0]
        base = struct.unpack_from(">II", engine, table + 4 + 8)[1]
        struct.pack_into(">II", engine, base + 20, len(engine) - base - 3 * 48, len(engine) - base)
        scene = self.read(self.level(bytes(engine), game="dlhd"), "dlhd")
        root = scene["objects"][0]["properties"]
        self.assertTrue(root["actor.Actor_7.skipped"].startswith("unreadable: error"))
        self.assertEqual(root["rc_count_actor"], 1)
        with self.assertRaises(struct.error):
            hd_actors.actor_model(bytes(engine), 7, base, True)

    def test_malformed_lookups_are_value_errors(self):
        for error in (KeyError(57600), IndexError("index out of range"), struct.error("unpack_from")):
            def broken(path, options, error=error):
                raise error
            with self.assertRaisesRegex(ValueError, "malformed"):
                rc._guard(broken)("x", {})

    def test_actor_model_reasons(self):
        engine = with_resident(engine_blob(), [(5, skinned())])
        self.assertIsInstance(hd_actors.actor_model(engine, 5), dict)
        self.assertEqual(hd_actors.actor_model(engine, 9), "not in the model table")
        self.assertEqual(hd_actors.actor_model(engine_blob(), 5), "no resident model table")


if __name__ == "__main__":
    unittest.main()
