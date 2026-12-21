"""rc.actor on synthetic later-profile caches: skinned Moby models, skeletons and their materials."""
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
from test_rc_later_level import shader_record, textures_dat  # noqa: E402
from spindle.core import registry, schema  # noqa: E402
from spindle.formats import rc  # noqa: E402
from spindle.formats.rc import actors, binary  # noqa: E402

UID = 0x0123456789ABCDEF
BROKEN = 0x42


def translation(x, y, z):
    """Row-vector storage (rows X, Y, Z, T) of a pure translation."""
    return pack("16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1)


def moby(weights_ok=True, drop=()):
    """One Moby: 3 bones (bone 1's parent is bone 2, listed after it), two primitives in segment 0, a bad segment 1."""
    def build(at):
        head = bytearray(160)
        struct.pack_into(">H", head, 24, 2)                      # segments
        struct.pack_into(">I", head, 40, at(0xD200))             # skeleton
        struct.pack_into(">I", head, 36, at(0xD300))             # segment table
        struct.pack_into(">f", head, 112, 0.5)                   # vertex scale
        struct.pack_into(">Q", head, 152, 0b01)                  # default segment mask: segment 0 only
        skel = pack("H2xII", 3, at(0xD210), at(0xD220))
        hierarchy = pack("Hh4x", 0, -1) + pack("Hh4x", 1, 2) + pack("Hh4x", 0, 0)
        binds = translation(0, 0, 0) + translation(0, 2, 0) + translation(0, 1, 0)
        segments = pack("2I", at(0xD400), 2) + pack("2I", at(0xD500), 1)
        prim_a = pack("IIHHBB2xI12xI", 0, 0, 0, 3, 2, 1, 3, at(0xD600)) + bytes(28)
        prim_b = pack("IIHHBB2xI12xI", 3, 84, 0, 3, 2, 0, 6, at(0xD610)) + bytes(28)
        prim_bad = pack("IIHHBB2xI12xI", 0, 0, 0, 1, 2, 1, 3, at(0xD600)) + bytes(28)   # indices past 1 vertex
        palettes = [(0xD600, pack("2H", 0, 2)), (0xD610, pack("2H", 1, 2))]
        sections = [(0xD100, bytes(head), 1, 160), (0xD200, skel, 1, 12), (0xD210, hierarchy, 3, 8),
                    (0xD220, binds, 3, 64), (0xD300, segments, 2, 8), (0xD400, prim_a + prim_b, 2, 64),
                    (0xD500, prim_bad, 1, 64)] + [(k, v, 1, len(v)) for k, v in palettes]
        index, verts = streams(weights_ok)
        sections += [(0x5600, pack("Q", 0x500), 1, 8), (0xE100, index, 1, len(index)),
                     (0xE200, verts, 1, len(verts))]
        return [row for row in sections if row[0] not in drop]
    return fx.ighw_with(build)[0]


def streams(weights_ok=True):
    index = pack("9H", 0, 1, 2, 0, 1, 2, 2, 1, 1)                 # prim B's second triangle is degenerate
    amounts = [(255, 0, 0, 0), (128, 127, 0, 0), (100, 155 if weights_ok else 154, 0, 0)]
    kind1 = b"".join(pack("3hh4B4B2e8x", x, y, 0, 0, *(0, 1, 0, 0), *a, u, v)
                     for (x, y, u, v), a in zip(((0, 0, 0, 0), (2, 0, 1, 0), (0, 2, 0, 1)), amounts))
    kind0 = b"".join(pack("3hh2e8x", x, 0, 0, tag, 0.5, 0.5) for x, tag in ((4, 4), (6, -4), (8, 1)))
    assert len(kind1) == 84 and len(kind0) == 60
    return index, kind1 + kind0


def cache(path, weights_ok=True, broken=None, bad_cinematic=False):
    """A level cache with one actor model; broken: a second model (uid BROKEN) given as section kinds to leave out."""
    mob = moby(weights_ok)
    models = pack("QII", UID, 0, len(mob))
    if broken:
        second = moby(drop=broken)
        models += pack("QII", BROKEN, len(mob), len(second))
        mob += second
    cine, _ = fx.ighw([(0x17400, pack("Q8x", UID), 1, 16)])
    if bad_cinematic:
        cine = b"IGHX" + cine[4:]
    shader, _ = fx.ighw([(0x5000, shader_record((0, -1, -1, -1, -1, -1), 0, 6, False), 1, 128),
                         (0x5D00, bytes(16) + pack("6I", 0x9001, 0, 0, 0, 0, 0) + bytes(24), 1, 64)])
    refs = {0x1D600: models, 0x1D800: pack("QII", 0xC1, 0, len(cine)),
            0x1D100: pack("QII", 0x500, 0, len(shader)), 0x1D180: pack("QII", 0x9001, 0, 8)}
    lookup, _ = fx.ighw([(k, v, 1, len(v)) for k, v in refs.items()] + [(0x1D140, bytes([6, 0, 2, 2]), 1, 4)])
    return fx.psarc(path, [("l/assetlookup.dat", lookup), ("l/zones.dat", b""), ("l/shaders.dat", shader),
                           ("l/textures.dat", textures_dat()), ("l/mobys.dat", mob), ("l/cinematics.dat", cine)])


class ActorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, "lv"))
        self.path = os.path.join(self.tmp.name, "lv", "level_cached.psarc")

    def read(self, **options):
        return rc.read_actor(self.path, {"game": "a4o", "texture_dir": os.path.join(self.tmp.name, "tex"), **options})

    def test_cinematic_actor(self):
        cache(self.path)
        for options in ({}, {"actors": "all"}, {"id": hex(UID)}):
            with self.subTest(options=options):
                scene = self.read(**options)
                schema.validate(scene)
                self.check(scene)

    def check(self, scene):
        self.assertEqual(scene["units"], {"up": "Y", "scale": 1.0})
        (skel,) = scene["skeletons"]
        self.assertEqual([b["name"] for b in skel["bones"]], ["Joint_000", "Joint_002", "Joint_001"])
        self.assertEqual([b["parent"] for b in skel["bones"]], [None, 0, 1])
        self.assertEqual(skel["bones"][2]["matrix"][1][3], 2.0)               # transposed: translation column
        (mesh,) = scene["meshes"]
        self.assertEqual(mesh["faces"], [[0, 1, 2], [3, 4, 5]])
        self.assertEqual(mesh["positions"][1], [1.0, 0.0, 0.0])                # int16 x 0.5
        self.assertEqual(mesh["uvs"][0][1], [1.0, 1.0])
        skin = mesh["skin"]
        self.assertEqual(skin["joints"][0], [0])
        self.assertEqual(skin["joints"][1], [0, 1])                           # palette (0, 2) -> Joint_002 at 1
        self.assertEqual(skin["weights"][1], [128 / 255, 127 / 255])
        self.assertIs(skin["normalize"], False)                             # raw byte/255, kept as stored
        self.assertEqual(skin["joints"][3], [1])                              # rigid tag 4 -> palette[1] = 2
        self.assertEqual(skin["joints"][5], [2])                              # tag 1 -> palette[0] = bone 1
        self.assertIn("5 4 4", mesh["properties"]["degenerate"])
        self.assertTrue(mesh["properties"]["source"].startswith("seg0.0: "))
        self.assertFalse([k for k in scene["objects"][0]["properties"] if k.startswith(("mesh.", "material."))])
        rig, body = scene["objects"][1], scene["objects"][2]
        self.assertEqual(rig["properties"]["rc_bone_flags"], "0 1 0")
        self.assertEqual(body["armature"], 1)
        self.assertEqual(scene["materials"][0]["alpha_mode"], "BLEND")

    def test_model_without_index_stream_is_skipped(self):
        # A Moby without its index stream (section 0xE100) is recorded as skipped; the other model still reads.
        cache(self.path, broken={0xE100})
        scene = self.read(actors="all")
        schema.validate(scene)
        root = scene["objects"][0]["properties"]
        self.assertIn("missing IGHW section e100", root["actor.42.skipped"])
        self.assertEqual(root["rc_count_actor"], 1)
        self.assertEqual(len(scene["skeletons"]), 1)

    def test_id_does_not_parse_cinematics(self):
        cache(self.path, bad_cinematic=True)
        scene = self.read(id=hex(UID))
        schema.validate(scene)
        self.assertEqual(scene["objects"][0]["properties"]["rc_count_actor"], 1)
        # Must-fail control: the default (cinematic actors) needs the cinematics and stops at the bad one.
        with self.assertRaisesRegex(ValueError, "IGHW"):
            self.read()

    def test_actor_ids(self):
        # Row indices of tods and qfb in decimal, in names and in source_actor_id alike; uids in hex.
        self.assertEqual(actors.actor_id(10, True), "10")
        self.assertEqual(actors.actor_id(UID, False), "123456789abcdef")

    def test_skipped_model_is_recorded(self):
        cache(self.path)
        with self.assertRaisesRegex(ValueError, "No actor"):
            self.read(id="0x42")

    # Must-fail controls.
    def test_bad_weight_sum_fails(self):
        cache(self.path, weights_ok=False)
        with self.assertRaisesRegex(ValueError, "No actor"):
            self.read()

    def test_weight_rules(self):
        for tag in (-4, 4):
            self.assertEqual(actors.weights(struct.pack(">6xh", tag), 0, 0, [10, 7]), [(7, 255)])
        for tag in (0, 2, 7):
            with self.assertRaises(ValueError):
                actors.weights(struct.pack(">6xh", tag), 0, 0, [10, 7])
        data = bytes(8) + bytes([1, 0, 255, 1, 120, 100, 0, 35])
        self.assertEqual(dict(actors.weights(data, 0, 1, [10, 7])), {7: 155, 10: 100})
        with self.assertRaises(ValueError):
            actors.weights(bytes(16), 0, 1, [10])
        with self.assertRaises(ValueError):
            actors.weights(struct.pack(">6xh", 4)[::-1], 0, 0, [10, 7])   # byte-swapped tag

    def test_corrupt_archive_block_is_a_reader_error(self):
        # Every later-game reader of a level cache, with zlib and lzma blocks: a damaged block is refused as the
        # reader's malformed input (registry.ReaderError, exit 2), not an unhandled codec error.
        registry.load_formats()
        cache(self.path)
        source = binary.Archive(self.path)
        entries = [(name, source.entry(i)) for i, name in enumerate(source.names, 1)]
        for codec in ("zlib", "lzma"):
            fx.psarc(self.path, entries, codec)
            self.assertGreater(fx.corrupt_blocks(self.path), 0)
            for reader in ("rc.actor", "rc.level"):
                with self.subTest(codec=codec, reader=reader):
                    with self.assertRaisesRegex(registry.ReaderError, f"^{reader}: .*Corrupt PSARC {codec} block"):
                        registry.run_reader(registry.registry.get(reader), self.path,
                                            {"game": "a4o", "texture_dir": os.path.join(self.tmp.name, "tex")})

    def test_wrong_profile_fails(self):
        cache(self.path)
        with self.assertRaisesRegex(ValueError, "option game"):
            rc.read_actor(self.path, {"game": "rc1"})


if __name__ == "__main__":
    unittest.main()
