"""Tools of Destruction (tods) parts ported from Insomniac_Blender, on synthetic level caches built here.

Every input is generated from numbers in this file (rc_fixtures writers); no game file is opened.
"""
import math
import os
import struct
import sys
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import rc_fixtures as fx  # noqa: E402
from rc_fixtures import pack  # noqa: E402
from test_rc_later_level import shader_record, textures_dat  # noqa: E402
from spindle.core import schema  # noqa: E402
from spindle.formats import rc  # noqa: E402
from spindle.formats.rc import tod_animations, tod_level  # noqa: E402

VERTEX = 0x80000000            # Moby stream pointers: high bit = vertices.dat section


def translation(x, y, z):
    """Row-vector storage (rows X, Y, Z, T) of a pure translation."""
    return pack("16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1)


def clip_header(at, name, flags, bones, frames, rate, control, frames_at, stride, refs, t16, t8):
    head = bytearray(0x40)
    struct.pack_into(">4H", head, 0, 0, flags, bones, frames)
    struct.pack_into(">I", head, 8, at(name) if name else 0)
    struct.pack_into(">2f", head, 0x14, 0.0, rate)
    struct.pack_into(">2I", head, 0x20, at(control) if control else 0, at(frames_at))
    struct.pack_into(">4H", head, 0x32, stride, refs, t16, t8)
    return bytes(head)


def control_block(rotations, ref_values=(), ref_masks=(), masks16=(), masks8=(), bases8=(), blend=(1, 1)):
    """A clip control block laid out as the decoder reads it (each array padded to 16 bytes)."""
    def padded(data):
        return data + bytes(-len(data) % 16)
    return (padded(b"".join(pack("4h", *q) for q in rotations)) + padded(pack(f"{len(ref_values)}h", *ref_values))
            + padded(pack(f"{len(ref_masks)}H", *ref_masks)) + padded(pack(f"{len(masks16)}H", *masks16))
            + padded(pack(f"{len(masks8)}H", *masks8)) + padded(pack(f"{len(bases8)}h", *bases8))
            + padded(bytes(blend)))


def track(bone, component, kind):
    """A 16-bit track mask: bone << 6 | kind << 4 | component << 2 | marker 2 (kind 0 rotation, 1 scale, 2 position)."""
    return bone << 6 | kind << 4 | component << 2 | 2


Z90 = (0, 0, 23170, 23170)          # int16 quaternion (x, y, z, w): 90 degrees about z
IDENTITY = (0, 0, 0, 32767)


def tods_main(clips="good", extra=None):
    """main.dat with one Moby (2 bones, a skinned triangle) and its inline clips, a shader and a texture.

    clips: "good" (a pair-frame clip and an 8-bit clip), "bad_marker" (adds a clip with a bad track mask),
    "no_table" (animation count without a table). extra(at) -> more sections.
    """
    def build(at):
        moby = bytearray(0xC0)
        struct.pack_into(">H", moby, 0x18, 1)                               # one bangle (segment)
        struct.pack_into(">I", moby, 0x20, at(0xD200))                      # skeleton
        struct.pack_into(">I", moby, 0x28, at(0xD300))                      # segment table
        struct.pack_into(">2I", moby, 0x34, VERTEX | 0, VERTEX | 0)         # index and vertex streams
        struct.pack_into(">f", moby, 0x3C, 0.25)                            # vertex scale
        struct.pack_into(">Q", moby, 0x70, 1)                               # default segment mask
        count = {"good": 2, "bad_marker": 3, "no_table": 2}[clips]
        struct.pack_into(">H", moby, 0x16, count)
        struct.pack_into(">I", moby, 0x24, 0 if clips == "no_table" else at(0xE000))
        skel = pack("HHIIIHH", 2, 0, at(0xD210), at(0xD220), 0, 0, 8)       # translation shift 8: 1/128
        hierarchy = pack("Hh4x", 0, -1) + pack("Hh4x", 0, 0)
        binds = translation(0, 0, 0) + translation(0, 1, 0)
        prim = pack("IIHHBB2xI12xI", 0, 0, 0, 3, 2, 1, 3, at(0xD600)) + bytes(28)
        sections = [(0xD100, bytes(moby), 1, 0xC0), (0xD200, skel, 1, len(skel)), (0xD210, hierarchy, 2, 8),
                    (0xD220, binds, 2, 64), (0xD300, pack("2I", at(0xD400), 1), 1, 8), (0xD400, prim, 1, 64),
                    (0xD600, pack("2H", 0, 1), 1, 4),
                    (0x5000, shader_record((at(0x5200), 0, 0, 0), 0, 0, True), 1, 128),
                    (0x5200, pack("I2xB17xHH", 0, 6, 4, 4) + bytes(4), 1, 32)]
        table = [at(0xE010), at(0xE020)] + ([at(0xE030)] if clips == "bad_marker" else [])
        # Clip A: one 16-bit position track (bone 1, x), stride 16 with no 8-bit tracks: stored (filler, real) pairs.
        head_a = clip_header(at, 0xE100, 4, 2, 4, 30.0, 0xE200, 0xE300, 16, 0, 1, 0)
        control_a = control_block([IDENTITY, Z90], masks16=[track(1, 0, 2)])
        frames_a = b"".join(pack("h14x", v) for v in (999, 256, 999, 512))
        # Clip B: one 8-bit position track (bone 0, y) on base 32700: values base + (delta << 2), 16-bit wrap.
        head_b = clip_header(at, 0xE110, 4, 2, 3, 30.0, 0xE210, 0xE310, 16, 0, 0, 1)
        control_b = control_block([IDENTITY, IDENTITY], masks8=[track(0, 1, 2)], bases8=[32700])
        frames_b = b"".join(pack("b15x", d) for d in (0, 1, 127))
        sections += [(0xE000, pack(f"{len(table)}I", *table), 1, 4 * len(table)),
                     (0xE010, head_a, 1, 0x40), (0xE020, head_b, 1, 0x40),
                     (0xE100, b"walk_cycle\0", 1, 11), (0xE110, b"wrap\0", 1, 5),
                     (0xE200, control_a, 1, len(control_a)), (0xE210, control_b, 1, len(control_b)),
                     (0xE300, frames_a, 1, len(frames_a)), (0xE310, frames_b, 1, len(frames_b))]
        if clips == "bad_marker":
            head_c = clip_header(at, 0, 4, 2, 2, 30.0, 0xE220, 0xE300, 16, 0, 1, 0)
            control_c = control_block([IDENTITY, IDENTITY], masks16=[track(1, 0, 2) & ~3])   # marker 0
            sections += [(0xE030, head_c, 1, 0x40), (0xE220, control_c, 1, len(control_c))]
        if extra:
            sections += extra(at)
        return sections
    return fx.ighw_with(build)[0]


def moby_vertices():
    """Three 28-byte skinned vertices (palette slots 0/1) and one triangle."""
    verts = b"".join(pack("3hh4B4B2e8x", x, y, 0, 0, 0, 1, 0, 0, 255 - w, w, 0, 0, 0.0, 0.0)
                     for x, y, w in ((0, 0, 0), (4, 0, 0), (0, 4, 255)))
    index = pack("3H", 0, 1, 2)
    return verts, index


def tods_vertices(extra_vertices=b"", extra_index=b""):
    verts, index = moby_vertices()
    verts += extra_vertices
    index += extra_index
    data, _ = fx.ighw([(0x9000, verts, 1, len(verts)), (0x9100, index, 1, len(index))])
    return data


# Level geometry after the Moby data in vertices.dat: a Tie (4 x 20 bytes at 84), its lightmap-UV stream (at 164),
# a UFrag (3 x 24 bytes at 180). Indices (u16 units): the Moby's 3, the Tie's 12 at 3, the UFrag's 3 at 15.
LIGHTMAP_UVS = ((0.0, 0.0), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5))


# Then a Shrub (4 x 14 bytes at 252; 6 indices at 18), a foliage branch (3 x 20 bytes at 308; 3 indices at 24), its
# card corners (4 x 8 bytes at 368) and card centre (8 bytes at 400).
def level_vertices(stream=LIGHTMAP_UVS):
    from test_rc_later_level import TIE_INDEX, tie_vertices
    terrain = b"".join(pack("4h2e2e8x", x, 0, z, 0, u, v, u / 2, v / 2)
                       for x, z, u, v in ((0, 0, 0.0, 0.5), (512, 0, 0.5, 0.5), (0, 512, 0.0, 0.0)))
    uvs = b"".join(pack("2e", *uv) for uv in stream)
    shrub = b"".join(pack("3hH2eH", x, y, 0, 7, u, v, 9) for x, y, u, v in
                     ((0, 0, 0, 0), (256, 0, 1, 0), (256, 512, 1, 1), (0, 512, 0, 1)))
    branch = b"".join(pack("6e8x", x, y, 0, 1, u, v) for x, y, u, v in ((0, 0, 0, 0), (1, 0, 1, 0), (0, 3, 0, 1)))
    corners = b"".join(pack("4e", *c) for c in ((-1, 0, 0, 1), (1, 0, 1, 1), (1, 2, 1, 0), (-1, 2, 0, 0)))
    centre = pack("3eH", 5, 0, 0, 0)
    assert len(terrain) == 72 and len(shrub) == 56 and len(branch) == 60
    return tods_vertices(tie_vertices() + uvs + terrain + shrub + branch + corners + centre,
                         pack("12H", *TIE_INDEX) + pack("3H", 0, 1, 2) + pack("6H", 0, 1, 2, 0, 2, 3)
                         + pack("3H", 0, 1, 2))


def level_sections(uv_tag=0x0000, pool_stride=0x20, shrub_bits=0b11, shrub_instances=3, foliage_model=0xA200,
                   cube_word=0x8506, fog_far=100.0, lightmap_width=2, cube_bytes=None, cube_size=2, cube_mips=1):
    def sections(at):
        tie = pack("I11xB4xI8x3f", at(0x3410), 1, 84, 1.0, 1.0, 1.0) + bytes(84)
        mesh = bytearray(64)
        struct.pack_into(">IHHH", mesh, 0, 3, 0, 0, 4)                     # index 3, first 0, stream 0, nv 4
        struct.pack_into(">B", mesh, 0x0E, 1)                               # lightmap-UV stream present
        struct.pack_into(">I", mesh, 0x10, 12)
        struct.pack_into(">H", mesh, 0x28, 0)                               # shader 0

        def placement(t, lightmap):
            row = bytearray(0x80)
            row[:64] = pack("16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, *t, 1)
            struct.pack_into(">I", row, 0x50, at(0x3400))
            struct.pack_into(">H", row, 0x5A, lightmap)
            struct.pack_into(">f", row, 0x60, 0.75)
            return bytes(row)

        ufrag = bytearray(0x80)
        struct.pack_into(">Q", ufrag, 0, 0x1122334455667788)
        struct.pack_into(">IIHHHHH", ufrag, 0x40, 15, 180, 3, 3, 0, 1, 0)     # lightmap 1 at +0x4E, shader 0
        struct.pack_into(">3f", ufrag, 0x60, 256, 0, 0)
        pool = (pack("IHH16xHH4x", 16, 1, 0x8501, lightmap_width, 2)       # swizzled A8R8G8B8, LOCAL
                + pack("IHH16xHH4x", 0, 1, 0x8602, 4, 4))                  # location 2: main memory
        anims = pack("3I20x", 1, 1, 0)
        anims += pack("HHHxxI4x3f", 0x1000, 4, 0, 0, 0.25, 0.0, 0.01) + bytes(36)
        anims += pack("HHHxxI4x3f", uv_tag, 4, 0, 0, 0.0, 0.5, 0.0) + bytes(36)
        shrub = pack("3I20xH14x", 252, 18, 6, 0)
        container = bytearray(0x130)
        struct.pack_into(">4I", container, 0, shrub_instances, 0x10, 1, 0xD0)
        for i in range(3):
            struct.pack_into(">3ff3f4x3f", container, 0x10 + 0x40 * i, 10 * i, 0, 0, 2.0, 1, 0, 0, 0, 1, 0)
        struct.pack_into(">8B", container, 0xD0 + 0x40, 1, 0, 2, 1, 0, 0, 0, 0)   # (count, offset) ranges
        struct.pack_into(">I", container, 0xD0 + 0x4C, shrub_bits)               # classes 1 and 0, high to low
        foliage = bytearray(0xB0)
        struct.pack_into(">I", foliage, 0x08, 0)                                 # texture ordinal 0
        struct.pack_into(">I", foliage, 0x18, 308)
        struct.pack_into(">IHH", foliage, 0x20, 24, 3, 0)                        # branch LOD 0
        struct.pack_into(">3I", foliage, 0x40, 368, 400, 1)
        struct.pack_into(">HHf", foliage, 0x50, 0, 4, 10.0)                      # card LOD 0: corners 0-4
        place_foliage = bytearray(0xE0)
        place_foliage[:64] = pack("16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 20, 1)
        struct.pack_into(">I", place_foliage, 0xC4, at(foliage_model))
        fog = bytearray(0xF0)
        struct.pack_into(">6f", fog, 0x40, 0.5, 0.6, 0.7, 10.0, fog_far, 0.8)
        struct.pack_into(">I2f4x3fI", fog, 0x70, 1, 0.5, 0.9, 0.6, 2.2, 0.6, 1)
        lighting = bytearray(0x80)
        struct.pack_into(">3I", lighting, 0, 2, 0, 3)
        struct.pack_into(">3f4x3f4x3f4x3f4x3f", lighting, 0x20, 0.1, 0.1, 0.2, 1, 0.9, 0.8, 0.2, 0.2, 0.3,
                         0, 1, 0, 1, 0, 0)
        # One swizzled ARGB8 cube in main memory (0x9650), by default 2x2 with one mip: six faces of 16 bytes, padded
        # to 128. Face f's top mip is ARGB (255, 10 f, 20, 30); its smaller mips are (1, 2, 3, 4).
        cube = pack("IHH16xHH4x", 0, cube_mips, cube_word, cube_size, cube_size)
        faces = b""
        for f in range(6):
            face = bytes([255, 10 * f, 20, 30] * cube_size ** 2)
            face += b"".join(bytes([1, 2, 3, 4] * max(1, cube_size >> m) ** 2) for m in range(1, cube_mips))
            faces += face + bytes(-len(face) % 128)
        faces = faces[:cube_bytes]
        return [(0x7100, bytes(fog), 1, 0xF0), (0x8B00, bytes(lighting), 1, 0x80), (0x5920, cube, 1, 0x20),
                (0x9650, faces, 1, len(faces)),
                (0xB100, shrub + shrub, 2, 0x30), (0x9540, bytes(container), 1, len(container)),
                (0xA200, bytes(foliage), 1, 0xB0), (0x9340, bytes(place_foliage), 1, 0xE0),
                (0x3400, tie, 1, 0x80), (0x3410, bytes(mesh), 1, 64),
                (0x9240, placement((10, 0, 0), 0) + placement((0, 0, 10), 0xFFFF), 2, 0x80),
                (0x6200, bytes(ufrag), 1, 0x80), (0x5400, pool[:pool_stride * 2], 2, pool_stride),
                (0x5C00, anims, 1, len(anims))]
    return sections


class TodsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = os.path.join(self.tmp.name, "lv")
        os.makedirs(self.folder)
        self.path = os.path.join(self.folder, "level_cached.psarc")

    def cache(self, main, vertices=None, more=()):
        fx.psarc(self.path, [("l/main.dat", main), ("l/vertices.dat", vertices or tods_vertices()),
                             ("l/textures.dat", textures_dat())] + list(more))

    def level(self, **options):
        return rc.read_level(self.path, {"game": "tods", "texture_dir": os.path.join(self.tmp.name, "tex"),
                                         **options})

    def actors(self, **options):
        return rc.read_actor(self.path, {"game": "tods", "actors": "all",
                                         "texture_dir": os.path.join(self.tmp.name, "tex"), **options})

    def skipped_part(self, part, error, **options):
        """Read the level, check that part's error is recorded and that the Ties and terrain still import."""
        scene = self.level(**options)
        schema.validate(scene)
        root = scene["objects"][0]["properties"]
        self.assertRegex(root[f"{part}.error"], error)
        names = [o["name"] for o in scene["objects"]]
        self.assertEqual([n for n in names if n.startswith(("Tie_", "Terrain_"))],
                         ["Tie_0_00000", "Tie_0_00001", "Terrain_0_00000"])
        return scene, root, {o["name"]: o for o in scene["objects"]}


class TodsAnimationTest(TodsTest):
    def test_inline_clips(self):
        self.cache(tods_main())
        scene = self.actors()
        schema.validate(scene)
        rig = scene["objects"][1]
        props = rig["properties"]
        self.assertEqual(props["rc_animation_count"], 2)
        anims = {a["name"]: a for a in scene["animations"]}
        self.assertEqual(set(anims), {"Actor_0_walk_cycle", "Actor_0_wrap"})
        walk = anims["Actor_0_walk_cycle"]
        self.assertEqual(walk["skeleton"], 0)
        # Pair rule: 4 stored records are 2 real keys (the second of each pair) at half the rate.
        self.assertEqual(walk["fps"], 15.0)
        (bone1,) = walk["tracks"]
        self.assertEqual((bone1["bone"], bone1["frames"]), ("Joint_001", [0, 1]))
        # 256 and 512 at 1/128: local x 2 and 4; the rest local is (0, 1, 0), so the pose location is (2, 0, 0).
        self.assertEqual([round(v, 6) for v in bone1["location"][0]], [2.0, 0.0, 0.0])
        self.assertEqual([round(v, 6) for v in bone1["location"][1]], [4.0, 0.0, 0.0])
        # Untouched rotation of a non-additive clip: the control's reference rotation (90 degrees about z).
        w, x, y, z = bone1["rotation"][0]
        self.assertAlmostEqual(w, math.sqrt(0.5), places=4)
        self.assertAlmostEqual(z, math.sqrt(0.5), places=4)
        self.assertTrue(props["animation.0.pair_frames"])
        self.assertEqual(props["animation.0.stored_frames"], 4)
        self.assertEqual(props["animation.0.name"], "walk_cycle")
        wrap = anims["Actor_0_wrap"]
        self.assertFalse(props["animation.1.pair_frames"])
        (bone0,) = wrap["tracks"]
        self.assertEqual(bone0["bone"], "Joint_000")
        # 32700 + (delta << 2): 32700, 32704 and 32700 + 508 wrapped to -32328; then / 128.
        self.assertEqual([round(loc[1], 6) for loc in bone0["location"]], [255.46875, 255.5, -252.5625])

    def test_bad_marker_clip_is_recorded(self):
        self.cache(tods_main("bad_marker"))
        scene = self.actors()
        schema.validate(scene)
        props = scene["objects"][1]["properties"]
        self.assertEqual(props["rc_animation_count"], 2)                     # the good clips still read
        self.assertIn("marker", props["animation.2.skipped"])

    def test_animations_off(self):
        self.cache(tods_main())
        scene = self.actors(animations="off")
        self.assertEqual(scene["animations"], [])
        self.assertNotIn("rc_animation_count", scene["objects"][1]["properties"])

    # Must-fail controls.
    def test_missing_table_skips_the_actor(self):
        self.cache(tods_main("no_table"))
        with self.assertRaisesRegex(ValueError, "No actor"):
            self.actors()

    def test_animations_only_for_tods(self):
        self.cache(tods_main())
        with self.assertRaisesRegex(ValueError, "tods only"):
            rc.read_actor(self.path, {"game": "qfb", "animations": "on"})

    def composed(self, flags):
        """Frame 0 of a one-frame clip decoded against two bones with known binds.

        Bone 0: identity bind, reference rotation 90 degrees about z, blend byte 0, no tracks. Bone 1: bind rotation
        90 degrees about z, uniform scale 2, translation (3, 1, 0); reference rotation 90 degrees about x, blend byte 1,
        a 16-bit position-x track of 256 and a scale-x track of 384 (both shift 8: 2.0 and 3.0).
        """
        locals_ = [[[1.0, 0, 0, 0], [0, 1.0, 0, 0], [0, 0, 1.0, 0], [0, 0, 0, 1.0]],
                   [[0, -2.0, 0, 3.0], [2.0, 0, 0, 1.0], [0, 0, 2.0, 0], [0, 0, 0, 1.0]]]
        control = control_block([Z90, (23170, 0, 0, 23170)], masks16=[track(1, 0, 2), track(1, 0, 1)], blend=(0, 1))
        data = bytes(16) + control + pack("2h12x", 256, 384)
        head = {"index": 0, "flags": flags, "bones": 2, "frames": 1, "name": "layer", "rate": 30.0, "control": 16,
                "frames_offset": 16 + len(control), "stride": 16, "refs": 0, "t16": 2, "t8": 0}
        frames, animated, _, pairs = tod_animations.decode_clip(data, head, locals_, (8, 8))
        self.assertFalse(pairs)
        return frames[0]

    def assertQuat(self, actual, expected):
        self.assertEqual([round(v, 4) for v in actual], [round(v, 4) for v in expected])

    def test_additive_clip(self):
        (t0, q0, s0), (t1, q1, s1) = self.composed(0x02 | 0x04)
        # Bone 0 is untouched with blend byte 0: its bind rotation, not the control's reference.
        self.assertQuat(q0, [0, 0, 0, 1])
        self.assertEqual((t0, s0), ([0.0, 0.0, 0.0], [1.0, 1.0, 1.0]))
        # Bone 1: bind_q x reference (z90 x x90 = (0.5, 0.5, 0.5, 0.5); x90 x z90 would give y = -0.5),
        # translation bind + value, scale bind x value.
        self.assertQuat(q1, [0.5, 0.5, 0.5, 0.5])
        self.assertEqual(t1, [5.0, 1.0, 0.0])
        self.assertEqual(s1, [6.0, 2.0, 2.0])

    def test_delta_clip(self):
        (t0, q0, s0), (t1, q1, s1) = self.composed(0x200 | 0x04)
        # 0x200 without the additive flag: untouched rotations stay at the bind; translation and scale add to it.
        self.assertQuat(q0, [0, 0, 0, 1])
        self.assertQuat(q1, [0, 0, math.sqrt(0.5), math.sqrt(0.5)])
        self.assertEqual(t1, [5.0, 1.0, 0.0])
        self.assertEqual(s1, [5.0, 2.0, 2.0])

    def test_plain_clip_control(self):
        # Must-fail control for the two above: with neither flag the values replace the bind's.
        (t0, q0, s0), (t1, q1, s1) = self.composed(0x04)
        self.assertQuat(q0, [0, 0, math.sqrt(0.5), math.sqrt(0.5)])
        self.assertQuat(q1, [math.sqrt(0.5), 0, 0, math.sqrt(0.5)])
        self.assertEqual((t1, s1), ([2.0, 1.0, 0.0], [3.0, 2.0, 2.0]))

    def test_rules(self):
        self.assertEqual(tod_animations.mask(track(3, 2, 2)), (3, 2, 2))
        for raw in (track(3, 2, 2) & ~3, track(0, 0, 3), track(0, 3, 2)):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                tod_animations.mask(raw)
        self.assertEqual(tod_animations._wrap_i16(32767, 4), -32765)
        self.assertEqual(tod_animations.recover_shift(0x0800), 8)               # byte-swapped shift
        head = {"stride": 16, "t16": 1, "t8": 0, "frames": 4, "rate": 30.0, "frames_offset": 0}
        self.assertEqual(tod_animations.effective(head)[0]["frames"], 2)
        # Without the pair rule (an 8-bit track present), every stored record is a frame.
        self.assertEqual(tod_animations.effective({**head, "t8": 1})[0]["frames"], 4)


class TodsVegetationTest(TodsTest):
    def test_shrubs_and_foliage(self):
        self.cache(tods_main(extra=level_sections()), level_vertices())
        scene = self.level()
        schema.validate(scene)
        root = scene["objects"][0]["properties"]
        self.assertEqual((root["rc_count_shrub"], root["rc_count_foliage"]), (3, 1))
        objects = {o["name"]: o for o in scene["objects"]}
        first, second = objects["Shrub_0_00000"], objects["Shrub_0_00001"]
        # The class bits are taken high to low: the first range is class 1, the second class 0.
        self.assertEqual((first["properties"]["shrub_class"], second["properties"]["shrub_class"]), (1, 0))
        self.assertEqual((first["properties"]["source_instance"], second["properties"]["source_instance"]), (0, 1))
        self.assertEqual(second["translation"], [10.0, 0.0, 0.0])                # yards: source units kept
        self.assertEqual(second["scale"], [2.0, 2.0, 2.0])
        self.assertNotEqual(first["mesh"], second["mesh"])                       # two descriptors
        self.assertIs(second["mesh"], objects["Shrub_0_00002"]["mesh"])          # instanced
        shrub = scene["meshes"][second["mesh"]]
        self.assertEqual(shrub["positions"][2], [1.0, 2.0, 0.0])                 # int16 / 256
        self.assertEqual(shrub["faces"], [[0, 1, 2], [0, 2, 3]])
        self.assertEqual(shrub["uvs"][0][2], [1.0, 0.0])
        self.assertEqual(scene["materials"][shrub["face_materials"][0]]["name"], "Shader_00000000")
        foliage = objects["Foliage_0_00000"]
        self.assertEqual(foliage["translation"], [0.0, 0.0, 20.0])
        mesh = scene["meshes"][foliage["mesh"]]
        self.assertEqual(mesh["faces"], [[0, 1, 2], [3, 4, 5], [6, 3, 5]])
        self.assertEqual(mesh["positions"][1], [1.0, 0.0, 0.0])                  # half-float branch, yards
        self.assertEqual(mesh["positions"][5], [6.0, 2.0, 0.0])                  # card: centre + (size x, size y, 0)
        mat = scene["materials"][mesh["face_materials"][0]]
        self.assertEqual((mat["name"], mat["alpha_mode"], mat["double_sided"]), ("Foliage_T0000", "CLIP", True))
        self.assertEqual(mat["textures"][0]["role"], "base_color")

    # Must-fail controls: a malformed Shrub or Foliage part is recorded and skipped; the rest of the level reads.
    def test_cluster_mask_and_ranges_must_agree(self):
        self.cache(tods_main(extra=level_sections(shrub_bits=0b111)), level_vertices())
        scene, root, objects = self.skipped_part("shrub", "2 ranges for 3 classes")
        self.assertEqual((root["rc_count_shrub"], root["rc_count_foliage"]), (0, 1))
        self.assertIn("Foliage_0_00000", objects)

    def test_shrub_instances_must_match_the_clusters(self):
        for instances, error in ((2, "out of bounds"), (4, "instance 3 is not referenced")):
            with self.subTest(instances=instances):
                self.cache(tods_main(extra=level_sections(shrub_instances=instances)), level_vertices())
                scene, root, objects = self.skipped_part("shrub", error)
                # Placements and meshes made before the error are removed with the part.
                self.assertFalse([n for n in objects if n.startswith("Shrub_")])
                self.assertFalse([m for m in scene["meshes"] if m["name"].startswith("Shrub_")])
                self.assertEqual(root["rc_count_shrub"], 0)

    def test_foliage_placement_needs_a_descriptor(self):
        self.cache(tods_main(extra=level_sections(foliage_model=0x3400)), level_vertices())
        scene, root, objects = self.skipped_part("foliage", "unknown descriptor")
        self.assertEqual((root["rc_count_shrub"], root["rc_count_foliage"]), (3, 0))
        self.assertNotIn("Foliage_0_00000", objects)


def strings_section(kind, names):
    """A blob of NUL-terminated names and a function giving each name's pointer once the section is placed."""
    blob, where = b"", {}
    for name in names:
        where[name] = len(blob)
        blob += name.encode() + b"\0"
    return (kind, blob, 1, len(blob)), lambda at, name: at(kind) + where[name]


def level_debug_dat(tie_instances=2):
    """A level DEBUG.DAT with names for every table the synthetic level has (tie_instances: records in 0x72C0)."""
    names = ["proto/tie_a", "tieA", "tieB", "proto/shrub_1", "proto/shrub_0", "bushA", "bushB", "bushC",
             "proto/fern", "fernA", "shader/rock", "tex/rock_c.tga", "mobyA", "mobyB", "proto/crate"]
    section, ptr = strings_section(0x10, names)

    def proto(at, *items):
        return b"".join(pack("QII", 0x1000 + i, ptr(at, n), 0) for i, n in enumerate(items))

    def inst(at, *items):
        return b"".join(bytes(range(i, i + 16)) + pack("IHH", ptr(at, n), 0, 0) for i, n in enumerate(items))

    def build(at):
        ties = inst(at, "tieA", "tieB")[:0x18 * tie_instances]
        shader = pack("8xI20xI12x", ptr(at, "shader/rock"), ptr(at, "tex/rock_c.tga"))
        return [section, (0x9280, proto(at, "proto/tie_a"), 1, 0x10), (0x72C0, ties, tie_instances, 0x18),
                (0x9580, proto(at, "proto/shrub_0", "proto/shrub_1"), 2, 0x10),
                (0x7560, inst(at, "bushA", "bushB", "bushC"), 3, 0x18), (0x9380, proto(at, "proto/fern"), 1, 0x10),
                (0x74C0, inst(at, "fernA"), 1, 0x18), (0x5D00, shader, 1, 0x30),
                (0x73C0, inst(at, "mobyA", "mobyB"), 2, 0x18), (0x9480, proto(at, "proto/crate"), 1, 0x10)]
    return fx.ighw_with(build)[0]


def game_debug_dat(dense=True):
    section, ptr = strings_section(0x10, ["kEnumLookups", "kVTGenEnums", "ClassA", "ClassC"])

    def build(at):
        lookups = pack("2I", ptr(at, "kEnumLookups"), ptr(at, "kVTGenEnums"))
        classes = pack("3I", ptr(at, "ClassA"), 0, ptr(at, "ClassC"))
        rows = pack("4I", at(0x20), 2, 2, 0) + pack("4I", at(0x30), 3, 3 if dense else 1, 0)
        return [section, (0x20, lookups, 1, 8), (0x30, classes, 1, 12), (0x25600, rows, 2, 0x10)]
    return fx.ighw_with(build)[0]


def gameplay_dat(version=(0, 2), stride=0x48):
    """gameplay.dat with two Moby rows: one with a class block (class 2), one without (stride: the section's)."""
    def build(at):
        block = b"IGHW" + pack("HHI4x", *version, 1) + pack("4I", 0x25200, 0x20, 1, 4) + pack("I12x", 2)
        rows = bytearray(0x90)
        struct.pack_into(">I", rows, 0, at(0x100))
        struct.pack_into(">3f3ff", rows, 0x18, 0.9144, 0, 0, 0, 0, math.pi / 2, 2.0)
        struct.pack_into(">3f3ff", rows, 0x48 + 0x18, 0, 0, 1.8288, 0, 0, 0, 1.0)
        return [(0x7340, bytes(rows), 2, stride), (0x100, block, 1, len(block))]
    return fx.ighw_with(build)[0]


class TodsNamesTest(TodsTest):
    def files(self, level=None, game=None):
        level_path = os.path.join(self.tmp.name, "DEBUG.DAT")
        game_path = os.path.join(self.tmp.name, "game_DEBUG.DAT")
        with open(level_path, "wb") as stream:
            stream.write(level or level_debug_dat())
        with open(game_path, "wb") as stream:
            stream.write(game or game_debug_dat())
        return {"debug_dat": level_path, "game_debug_dat": game_path}

    def test_gameplay_mobys_and_names(self):
        self.cache(tods_main(extra=level_sections()), level_vertices(), [("l/gameplay.dat", gameplay_dat())])
        scene = self.level(**self.files())
        schema.validate(scene)
        objects = {o["name"]: o for o in scene["objects"]}
        root = scene["objects"][0]["properties"]
        self.assertEqual(root["rc_count_moby"], 2)
        first, second = objects["Moby_0_00000"], objects["Moby_0_00001"]
        self.assertEqual((first["properties"]["class_id"], first["properties"]["class_name"]), (2, "ClassC"))
        self.assertNotIn("class_id", second["properties"])                    # null class pointer
        self.assertEqual([round(v, 6) for v in first["translation"]], [1.0, 0.0, 0.0])   # metres / 0.9144
        self.assertEqual([round(v, 6) for v in second["translation"]], [0.0, 0.0, 2.0])
        self.assertEqual([round(v, 6) for v in first["scale"]], [2.0, 2.0, 2.0])
        w, x, y, z = first["rotation"]
        self.assertAlmostEqual(w, math.sqrt(0.5), places=5)
        self.assertAlmostEqual(z, math.sqrt(0.5), places=5)
        self.assertEqual(first["properties"]["source_name"], "mobyA")
        tie = objects["Tie_0_00001"]["properties"]
        self.assertEqual(tie["source_name"], "tieB")
        self.assertEqual(tie["source_guid"], "04030201-0605-0807-090a-0b0c0d0e0f10")   # little-endian GUID
        self.assertEqual(scene["meshes"][objects["Tie_0_00000"]["mesh"]]["properties"]["source_name"],
                         "proto/tie_a")
        self.assertEqual(objects["Shrub_0_00002"]["properties"]["source_name"], "bushC")
        shrub_mesh = scene["meshes"][objects["Shrub_0_00000"]["mesh"]]
        self.assertEqual(shrub_mesh["properties"]["source_name"], "proto/shrub_1")      # class 1
        self.assertEqual(objects["Foliage_0_00000"]["properties"]["source_name"], "fernA")
        mats = {m["name"]: m for m in scene["materials"]}
        self.assertEqual(mats["Shader_00000000"]["properties"]["source_name"], "shader/rock")
        self.assertEqual(mats["Shader_00000000"]["properties"]["source_texture_paths"], "tex/rock_c.tga |  |  | ")

    def test_actor_prototype_name(self):
        self.cache(tods_main())
        scene = self.actors(debug_dat=self.files()["debug_dat"])
        self.assertEqual(scene["objects"][1]["properties"]["source_name"], "proto/crate")

    def test_without_names_or_gameplay(self):
        self.cache(tods_main(extra=level_sections()), level_vertices())
        scene = self.level()
        root = scene["objects"][0]["properties"]
        self.assertEqual(root["rc_gameplay"], "no gameplay.dat in the level cache")
        self.assertFalse([o for o in scene["objects"] if "source_name" in o.get("properties", {})])

    # Must-fail controls.
    def test_mismatched_table_is_not_used(self):
        self.cache(tods_main(extra=level_sections()), level_vertices(), [("l/gameplay.dat", gameplay_dat())])
        scene = self.level(**self.files(level=level_debug_dat(tie_instances=1)))
        root = scene["objects"][0]["properties"]
        self.assertEqual(root["debug_names.tie_instance.mismatch"], "1 names for 2 records")
        objects = {o["name"]: o for o in scene["objects"]}
        self.assertNotIn("source_name", objects["Tie_0_00000"]["properties"])
        self.assertEqual(objects["Moby_0_00000"]["properties"]["source_name"], "mobyA")   # other tables still used

    def test_bad_class_block_is_recorded(self):
        self.cache(tods_main(extra=level_sections()), level_vertices(), [("l/gameplay.dat", gameplay_dat((1, 1)))])
        scene = self.level(**self.files())
        objects = {o["name"]: o for o in scene["objects"]}
        self.assertIn("IGHW version 1.1", objects["Moby_0_00000"]["properties"]["class_error"])
        self.assertNotIn("class_id", objects["Moby_0_00000"]["properties"])

    def test_bad_gameplay_is_skipped(self):
        self.cache(tods_main(extra=level_sections()), level_vertices(),
                   [("l/gameplay.dat", gameplay_dat(stride=0x40))])
        scene, root, objects = self.skipped_part("gameplay", "Gameplay Moby section 7340 has stride 0x40")
        self.assertEqual(root["rc_count_moby"], 0)
        self.assertFalse([n for n in objects if n.startswith("Moby_")])

    def test_sparse_class_table_fails(self):
        self.cache(tods_main(extra=level_sections()), level_vertices(), [("l/gameplay.dat", gameplay_dat())])
        with self.assertRaisesRegex(ValueError, "not a dense table"):
            self.level(**self.files(game=game_debug_dat(dense=False)))

    def test_missing_name_file_fails(self):
        self.cache(tods_main(extra=level_sections()), level_vertices())
        with self.assertRaisesRegex(ValueError, "debug_dat"):
            self.level(debug_dat=os.path.join(self.tmp.name, "absent.dat"))


class TodsEnvironmentTest(TodsTest):
    def test_fog_lights_and_cubemaps(self):
        self.cache(tods_main(extra=level_sections()), level_vertices())
        scene = self.level()
        schema.validate(scene)
        root = scene["objects"][0]["properties"]
        self.assertEqual(root["environment.fog_near_far_amount"], "10 100 0.800000012")
        self.assertEqual(root["environment.bloom"], "0.5 0.899999976 0.600000024 2.20000005 0.600000024")
        self.assertIs(root["environment.bloom_colour_extract"], True)
        self.assertEqual((root["environment.lighting_version"], root["environment.light_volume_count"]), (2, 3))
        self.assertEqual(root["environment.light0_direction"], "0 1 0")
        self.assertEqual(len(root["environment.fog_record"]), 0xF0 * 2)
        self.assertEqual(root["rc_count_cubemap"], 1)
        self.assertEqual(root["cubemap.0.faces"].split(), [f"Cube_0_{f}" for f in ("px", "nx", "py", "ny", "pz", "nz")])
        faces = [t for t in scene["textures"] if t["name"].startswith("Cube_0_")]
        self.assertEqual({t["colorspace"] for t in faces}, {"Non-Color"})
        with open(faces[1]["path"], "rb") as stream:
            self.assertEqual(stream.read(8), b"\x89PNG\r\n\x1a\n")
        objects = {o["name"]: o for o in scene["objects"]}
        self.assertEqual(objects["Terrain_0_00000"]["properties"]["cubemap_index"], 0)

    def test_cube_faces_step_over_their_mip_chains(self):
        # 8x8 with two mips: 256 + 64 bytes per face, padded to 384. With one mip the stride would be 256 and face 1
        # would start inside face 0's second mip.
        self.cache(tods_main(extra=level_sections(cube_size=8, cube_mips=2)), level_vertices())
        scene = self.level()
        root = scene["objects"][0]["properties"]
        self.assertEqual(root["rc_count_cubemap"], 1)
        textures = {t["name"]: t["path"] for t in scene["textures"]}
        for f, label in enumerate(("px", "nx", "py", "ny", "pz", "nz")):
            with self.subTest(face=label):
                self.assertEqual(png_rgba(textures[f"Cube_0_{label}"]), (8, 8, bytes([10 * f, 20, 30, 255]) * 64))

    # Must-fail controls.
    def test_implausible_fog_is_recorded(self):
        self.cache(tods_main(extra=level_sections(fog_far=5.0)), level_vertices())
        root = self.level()["objects"][0]["properties"]
        self.assertIs(root["environment.fog_implausible"], True)

    def test_tie_table_with_rows_of_no_bytes_fails(self):
        main = bytearray(tods_main(extra=level_sections()))
        sections = struct.unpack_from(">I", main, 8)[0]
        (row,) = [32 + 16 * i for i in range(sections) if struct.unpack_from(">I", main, 32 + 16 * i)[0] == 0x3400]
        struct.pack_into(">I", main, row + 12, 0)
        self.cache(bytes(main), level_vertices())
        with self.assertRaisesRegex(ValueError, "Tie table"):
            self.level()

    def test_cube_without_cube_bit_is_skipped(self):
        self.cache(tods_main(extra=level_sections(cube_word=0x8502)), level_vertices())
        scene, root, objects = self.skipped_part("cubemap.0", "cube bit")
        self.assertEqual(root["rc_count_cubemap"], 0)
        self.assertNotIn("cubemap.0.faces", root)
        self.assertFalse([t for t in scene["textures"] if t["name"].startswith("Cube_")])
        self.assertEqual(root["rc_count_shrub"], 3)                          # the later parts still read

    def test_cube_overrun_is_skipped(self):
        self.cache(tods_main(extra=level_sections(cube_bytes=5 * 128)), level_vertices())
        self.skipped_part("cubemap.0", "overruns section 9650")

    def test_unknown_cube_format_is_unsupported_before_the_overrun_check(self):
        # Code 9 has no known texel size, so no face stride: reported as unsupported, not as an overrun.
        self.cache(tods_main(extra=level_sections(cube_word=0x8906, cube_bytes=128)), level_vertices())
        root = self.level()["objects"][0]["properties"]
        self.assertEqual(root["cubemap.0.unsupported_format"], 0x89)
        self.assertNotIn("cubemap.0.error", root)
        self.assertEqual(root["rc_count_cubemap"], 0)


def png_rgba(path):
    """(width, height, RGBA8 rows) of a PNG written by textures.png (filter 0 on every row)."""
    with open(path, "rb") as stream:
        data = stream.read()
    at, idat, size = 8, b"", None
    while at < len(data):
        (length,), kind = struct.unpack(">I", data[at:at + 4]), data[at + 4:at + 8]
        body = data[at + 8:at + 8 + length]
        if kind == b"IHDR":
            size = struct.unpack(">II", body[:8])
        elif kind == b"IDAT":
            idat += body
        at += 12 + length
    rows = zlib.decompress(idat)
    w, h = size
    assert all(rows[y * (4 * w + 1)] == 0 for y in range(h))
    return w, h, b"".join(rows[y * (4 * w + 1) + 1:(y + 1) * (4 * w + 1)] for y in range(h))


def collision_dat(marker=1, tie_offset=0xC0, reserved=0, world_component=0):
    """A collision.dat with two copies of a four-vertex prototype (three faces, one degenerate): one for a world
    record, one (at tie_offset) for a Tie record."""
    proto = bytearray(0xC0)
    struct.pack_into(">8H", proto, 0, 4, 0x60, marker, 3, 0xA0, 0, 0xB0, reserved)
    struct.pack_into(">3i", proto, 0x60, 1024, 0, -1024)
    # Vertices (0, 0, 0), (1024, 0, 0), (1024, 2048, 0), (0, 2048, 512), written by hand in the slot order
    # v0, v4, v1, v5, v2, v6, v3, v7 (not built from the reader's table, so a wrong table fails the test).
    lines = ((0, 0, 1024, 0, 1024, 0, 0, 0), (0, 0, 0, 0, 2048, 0, 2048, 0), (0, 0, 0, 0, 0, 0, 512, 0))
    for axis, line in enumerate(lines):
        struct.pack_into(">8H", proto, 0x70 + 16 * axis, *line)
    words = ((1 << 27) | (0 << 18) | (1 << 9) | 2, (0 << 18) | (2 << 9) | 3, (0 << 18) | (0 << 9) | 1)
    struct.pack_into(">3I", proto, 0xA0, *words)
    struct.pack_into(">3B", proto, 0xB0, 5, 6, 5)
    head = bytearray(0x80)
    struct.pack_into(">4I", head, 0, 0x80, 2, 0x180, 0x180)
    struct.pack_into(">2f", head, 0x20, 40.0, 0.025)
    struct.pack_into(">I", head, 0x30, 0x300)

    def record(flags, component, offset, t):
        rec = bytearray(0x80)
        struct.pack_into(">12f4f4f3f4x3f", rec, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, *t, 1, 0, 0, 0, 2,
                         -1, -1, -1, 1, 1, 1)
        struct.pack_into(">IIHH", rec, 0x70, flags << 24 | component, offset, 3, 0xC0)
        return bytes(rec)
    return (bytes(head) + record(0, world_component, 0, (0, 0, 0)) + record(0x20, 5, tie_offset, (10, 0, 0))
            + bytes(proto) * 2)


class TodsCollisionTest(TodsTest):
    def read(self, data, **options):
        fx.psarc(self.path.replace("level_cached", "level_uncached"), [("l/collision.dat", data)])
        return rc.read_collision(self.path.replace("level_cached", "level_uncached"), {"game": "tods", **options})

    def test_collision(self):
        game = os.path.join(self.tmp.name, "game_DEBUG.DAT")
        section, ptr = strings_section(0x10, ["kEnumLookups", "kMaterialID", "NONE", "MATERIAL_5"])

        def build(at):
            lookups = pack("2I", ptr(at, "kEnumLookups"), ptr(at, "kMaterialID"))
            values = pack("7I", ptr(at, "NONE"), 0, 0, 0, 0, ptr(at, "MATERIAL_5"), 0)
            rows = pack("4I", at(0x20), 2, 2, 0) + pack("4I", at(0x30), 7, 2, 0x01000000)   # head-flagged row
            return [section, (0x20, lookups, 1, 8), (0x30, values, 1, 28), (0x25600, rows, 2, 0x10)]
        with open(game, "wb") as stream:
            stream.write(fx.ighw_with(build)[0])
        scene = self.read(collision_dat(), game_debug_dat=game)
        schema.validate(scene)
        self.assertEqual(scene["units"], {"up": "Y", "scale": 0.9144})
        self.assertEqual([m["name"] for m in scene["meshes"]], ["Collision_00000000", "Collision_000000c0"])
        mesh = scene["meshes"][0]
        # Slot order 0, 4, 1, 5, ...: vertex 1 is in slot 2. (base + delta) / 1024 yards.
        self.assertEqual(mesh["positions"][1], [2.0, 0.0, -1.0])
        self.assertEqual(mesh["positions"][3], [1.0, 2.0, -0.5])
        self.assertEqual(mesh["faces"], [[0, 1, 2], [0, 2, 3]])
        self.assertEqual(mesh["properties"]["degenerate"].split()[:3], ["0", "0", "1"])
        self.assertEqual((mesh["properties"]["surface_flags"], mesh["properties"]["material_ids"]), ("1 0 0", "5 6 5"))
        mats = [scene["materials"][m] for m in mesh["face_materials"]]
        self.assertEqual([m["name"] for m in mats], ["Collision_5_1", "Collision_6_0"])
        self.assertIs(mats[0]["properties"]["no_wall_jump"], True)
        self.assertEqual(mats[0]["properties"]["collision_material_name"], "MATERIAL_5")
        objects = {o["name"]: o for o in scene["objects"]}
        tie = objects["Collision_Tie_000001"]
        self.assertEqual((tie["translation"], tie["properties"]["component_index"]), ([10.0, 0.0, 0.0], 5))
        self.assertEqual((objects["Collision_Terrain_000000"]["mesh"], tie["mesh"]), (0, 1))

    # Must-fail controls.
    def test_bad_prototype_and_records_fail(self):
        for data, error in ((collision_dat(marker=2), "quantisation marker 2"),
                            (collision_dat(tie_offset=0), "shared with other flags"),
                            (collision_dat(reserved=1), "reserved"),
                            (collision_dat(world_component=3), "component 3")):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.read(data)

    def test_only_tods(self):
        with self.assertRaisesRegex(ValueError, "option game"):
            rc.read_collision(self.path, {"game": "a4o"})


class TodsMaterialTest(TodsTest):
    def test_shader_constants(self):
        record = bytearray(0x80)
        struct.pack_into(">BBH", record, 0x10, 0x99, 4, 0x0102)               # 0x80 has no name
        struct.pack_into(">4f4f3f", record, 0x30, 1, 2, 3, 4, 0.5, 0.25, 1, 0, 0.02, -0.01, 12.0)
        props = tod_level.shader_constants(bytes(record), 0)
        self.assertEqual(props["tod_use_bits"], "parallax normal_map detail_map")
        self.assertEqual(props["tod_use_bits_value"], "99")                       # the unnamed bit is kept
        self.assertEqual(props["tod_control_bytes"], "0102")
        self.assertEqual(props["tod_reflection_tint"], "0.5 0.25 1 0")
        self.assertEqual(props["tod_detail_tiling"], 12.0)
        self.assertEqual(tod_level.shader_constants(bytes(0x80), 0)["tod_use_bits"], "none")

    def test_level_materials_carry_them(self):
        self.cache(tods_main(extra=level_sections()), level_vertices())
        scene = self.level()
        props = {m["name"]: m for m in scene["materials"]}["Shader_00000000"]["properties"]
        self.assertEqual((props["tod_use_bits"], props["tod_parallax_scale"]), ("none", 0.0))

    def test_b8_texture(self):
        from spindle.formats.rc import textures
        self.assertEqual(textures.swizzled_rgba(bytes([10, 20, 30, 40]), 0, 1, 2, 2),
                         bytes([10, 10, 10, 255, 20, 20, 20, 255, 30, 30, 30, 255, 40, 40, 40, 255]))

    # Must-fail control: B8 is read for tods only; another profile keeps it unsupported.
    def test_b8_only_for_tods(self):
        from spindle.formats.rc import ighw
        level = ighw.Level.__new__(ighw.Level)
        level.textures, level.high, level.pixels = {0: (0, 16, 1, 4, 4)}, {}, bytes(16)
        for game, kind in (("tods", "png"), ("a4o", None)):
            with self.subTest(game=game):
                level.game = game
                result = level.image(0)
                self.assertEqual(result[0] if result else None, kind)


class TodsLightmapTest(TodsTest):
    def test_lightmaps_and_uv_animations(self):
        self.cache(tods_main(extra=level_sections()), level_vertices())
        scene = self.level()
        schema.validate(scene)
        objects = {o["name"]: o for o in scene["objects"]}
        lit, unlit = objects["Tie_0_00000"]["properties"], objects["Tie_0_00001"]["properties"]
        self.assertEqual((lit["lightmap_index"], lit["lightmap_scale"], lit["lightmap_texture"]), (0, 0.75, "LM_0000"))
        self.assertNotIn("lightmap_index", unlit)
        textures = {t["name"]: t for t in scene["textures"]}
        self.assertTrue(textures["LM_0000"]["path"].endswith("_LM_0000.png"))
        tie = scene["meshes"][objects["Tie_0_00000"]["mesh"]]
        self.assertEqual(len(tie["uvs"]), 2)
        self.assertEqual(tie["uvs"][1], [[0.0, 1.0], [0.5, 1.0], [0.5, 0.5], [0.0, 0.5]])    # v flipped
        self.assertEqual(tie["properties"]["lightmap_uv_parts"], "0")
        self.assertIn("scroll_v=0.5", tie["properties"]["uv_animation"])
        terrain = objects["Terrain_0_00000"]
        self.assertEqual(terrain["properties"]["ufrag_id"], "1122334455667788")
        self.assertEqual(terrain["properties"]["lightmap_index"], 1)
        self.assertNotIn("lightmap_texture", terrain["properties"])
        root = scene["objects"][0]["properties"]
        self.assertIs(root["lightmap.1.not_local"], True)
        mesh = scene["meshes"][terrain["mesh"]]
        self.assertEqual(mesh["uvs"][1][1], [0.25, 0.75])                    # vertex +0x0C: (0.25, 0.25)
        # 0.01 rad per 60 Hz frame as stored (float32), applied as a rotation by -angle.
        self.assertIn("scroll_u=0.25 scroll_v=0 rotation_per_frame=0.00999999978", mesh["properties"]["uv_animation"])

    # Must-fail controls.
    def test_implausible_lightmap_stream_is_rejected(self):
        self.cache(tods_main(extra=level_sections()), level_vertices(((0.0, 0.0), (2.0, 0.0), (0.5, 0.5), (0, 0))))
        scene = self.level()
        objects = {o["name"]: o for o in scene["objects"]}
        tie = scene["meshes"][objects["Tie_0_00000"]["mesh"]]
        self.assertEqual(len(tie["uvs"]), 1)
        self.assertEqual(tie["properties"]["lightmap_uv_rejected"], "0")

    def test_uv_animation_tag_outside_its_block_is_skipped(self):
        self.cache(tods_main(extra=level_sections(uv_tag=0x2000)), level_vertices())
        scene, root, objects = self.skipped_part("uv_animations", "tag 0x2000 in the tie block")
        self.assertFalse([m for m in scene["meshes"] if "uv_animation" in m.get("properties", {})])
        self.assertEqual(objects["Tie_0_00000"]["properties"]["lightmap_texture"], "LM_0000")   # lightmaps still

    def test_lightmap_stride_is_skipped(self):
        self.cache(tods_main(extra=level_sections(pool_stride=0x10)), level_vertices())
        scene, root, objects = self.skipped_part("lightmaps", "stride is 0x10")
        tie = objects["Tie_0_00000"]["properties"]
        self.assertEqual(tie["lightmap_index"], 0)                           # the index is kept, no texture
        self.assertNotIn("lightmap_texture", tie)
        self.assertNotIn("lightmap.0.missing", root)
        self.assertFalse([t for t in scene["textures"] if t["name"].startswith("LM_")])

    def test_undecodable_lightmap_is_recorded(self):
        self.cache(tods_main(extra=level_sections(lightmap_width=3)), level_vertices())
        scene, root, objects = self.skipped_part("lightmap.0", "Unsupported swizzled dimensions")
        self.assertNotIn("lightmap_texture", objects["Tie_0_00000"]["properties"])
        self.assertEqual(objects["Tie_0_00000"]["properties"]["lightmap_index"], 0)


if __name__ == "__main__":
    unittest.main()
