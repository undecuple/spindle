"""Pure-Python tests of the Killzone 3 reader on synthetic files (tests/kz3_fixture.py). No Blender, no game data."""
import copy
import io
import json
import math
import os
import struct
import sys
import tempfile
import tracemalloc
import unittest
import zlib
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import kz3_fixture as fx  # noqa: E402
from spindle.core import registry, schema  # noqa: E402
from spindle.formats import kz3  # noqa: E402
from spindle.formats.kz3 import geometry, rttibin, sources, textures  # noqa: E402


def quiet(fn, *args):
    with redirect_stdout(io.StringIO()):
        return fn(*args)


class Kz3Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = os.path.join(self.tmp.name, "game")
        self.out = os.path.join(self.tmp.name, "out")
        fx.write(self.data)
        self.rtti = os.path.join(self.data, "rtti.json")
        self.core = os.path.join(self.data, "level.core")

    def options(self, **extra):
        opts = {"rtti": self.rtti, "shared": os.path.join(self.data, "shared.core"),
                "textures": os.path.join(self.out, "textures")}
        opts.update(extra)
        return opts

    def read(self, path=None, **extra):
        return quiet(kz3.read_level, path or self.core, self.options(**extra))

    def rewrite(self, name, data):
        with open(os.path.join(self.data, name), "wb") as out:
            out.write(data)


class LevelTest(Kz3Case):
    def setUp(self):
        super().setUp()
        self.scene = self.read()
        self.objects = {o["name"]: o for o in self.scene["objects"]}
        self.meshes = {m["name"]: m for m in self.scene["meshes"]}

    def test_valid_scene(self):
        self.assertIs(schema.validate(self.scene), self.scene)
        self.assertEqual(self.scene["units"], {"up": "Z", "scale": 1.0})

    def test_instancing(self):
        self.assertEqual(len(self.scene["meshes"]), 2)
        self.assertEqual(sorted(self.objects), ["crate_1", "crate_2", "level", "lod", "multi", "multi.0", "multi.1"])
        o = self.objects
        self.assertEqual(o["crate_1"]["mesh"], o["crate_2"]["mesh"])
        self.assertEqual(o["crate_1"]["mesh"], o["multi.0"]["mesh"])
        self.assertEqual(o["lod"]["mesh"], o["multi.1"]["mesh"])
        self.assertNotEqual(o["lod"]["mesh"], o["crate_1"]["mesh"])
        self.assertNotIn("mesh", o["multi"])
        root = self.scene["objects"].index(o["level"])
        self.assertTrue(all(o[n]["parent"] == root for n in ("crate_1", "crate_2", "lod", "multi")))
        multi = self.scene["objects"].index(o["multi"])
        self.assertEqual(o["multi.0"]["parent"], multi)
        self.assertEqual(o["lod"]["properties"]["kz3_lod_levels"], 2)

    def test_transforms(self):
        o = self.objects
        self.assertEqual(o["crate_1"]["translation"], [10, 0, 0])
        self.assertEqual(o["crate_1"]["scale"], [1, 1, 1])
        self.assertEqual(o["crate_2"]["translation"], [-10, 0, 0])
        self.assertEqual(o["crate_2"]["scale"], [2, 2, 2])
        w, x, y, z = o["crate_2"]["rotation"]
        self.assertAlmostEqual(w, math.sqrt(0.5))
        self.assertAlmostEqual(z, math.sqrt(0.5))
        self.assertEqual(o["multi.0"]["translation"], [0, 0, 5])
        self.assertAlmostEqual(o["multi.1"]["rotation"][3], math.sqrt(0.5))

    def test_quad_mesh(self):
        mesh = self.scene["meshes"][self.objects["crate_1"]["mesh"]]
        self.assertEqual(mesh["positions"], [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [2.0, 2.0, 0.0], [0.0, 2.0, 0.0]])
        self.assertEqual(mesh["faces"], [[0, 1, 2], [0, 2, 3]])
        for n in mesh["normals"]:
            self.assertAlmostEqual(n[2], 1.0)
        self.assertEqual(mesh["colors"][0], [1.0, 128 / 255, 0.0, 1.0])
        self.assertEqual(len(mesh["uvs"]), 2)
        self.assertEqual(mesh["uvs"][0][2], [2.0, 2.0])   # diffuse: the second pair, kept as stored
        self.assertEqual(mesh["uvs"][1][2], [1.0, 1.0])   # lightmap: the first pair
        self.assertEqual(mesh["properties"]["kz3_uv_layers"], "diffuse,lightmap")

    def test_streamed_mesh(self):
        mesh = self.meshes["sheet"]
        self.assertEqual(mesh["positions"], [list(map(float, p)) for p in fx.STREAMED])
        self.assertEqual(mesh["faces"], [[0, 1, 2]])
        self.assertEqual(len(mesh["uvs"]), 1)
        self.assertEqual(mesh["uvs"][0][1], [1.0, 1.0])   # two components: v flipped (stored 0)
        self.assertAlmostEqual(mesh["normals"][0][1], -1.0, places=3)

    def test_materials(self):
        mats = {m["name"]: m for m in self.scene["materials"]}
        self.assertEqual(sorted(mats), ["glass", "rock"])
        rock = mats["rock"]
        self.assertEqual((rock["alpha_mode"], rock["alpha_compare"]), ("CLIP", "GREATER"))
        self.assertAlmostEqual(rock["alpha_cutoff"], 128 / 255)
        self.assertFalse(rock["double_sided"])
        self.assertTrue(rock["depth_write"])
        roles = [(s["name"], s["role"], s["uv"]) for s in rock["textures"]]
        self.assertEqual(roles, [("inSampler0", "base_color", 0), ("inSampler1", "other", 0),
                                 ("inSampler_LM", "other", 1)])
        self.assertEqual(rock["textures"][0]["source"]["format"], "S3TC1")
        self.assertEqual(rock["textures"][1]["source"]["format"], "S3TC5")
        glass = mats["glass"]
        self.assertEqual((glass["alpha_mode"], glass["blend"]["mode"]), ("BLEND", "ALPHA"))
        self.assertTrue(glass["double_sided"])
        self.assertFalse(glass["depth_write"])
        self.assertEqual(glass["properties"]["kz3_technique"], "Deferred.Transparency")

    def test_textures(self):
        texs = self.scene["textures"]
        self.assertEqual([t["colorspace"] for t in texs], ["sRGB", "Non-Color", "Non-Color"])
        sizes = []
        for t in texs:
            with open(t["path"], "rb") as f:
                data = f.read()
            self.assertEqual(data[:4], b"DDS ")
            sizes.append((struct.unpack_from("<II", data, 12), data[84:88], len(data) - 128))
        self.assertEqual(sizes, [((8, 8), b"DXT1", 32), ((8, 8), b"DXT5", 64), ((4, 4), b"DXT1", 8)])
        with open(texs[1]["path"], "rb") as f:   # the streamed top level comes from the .corestream
            self.assertEqual(f.read()[128:], fx.dxt_chain(22, 8, 8, 1)[0])

    def test_counts(self):
        props = self.objects["level"]["properties"]
        self.assertEqual(props["kz3_instances_placed"], 4)
        self.assertEqual(props["kz3_instances_in_the_core"], 5)
        self.assertEqual(props["kz3_instances_without_a_readable_mesh_resource"], 1)
        self.assertEqual(props["kz3_external_references_not_resolved"], 1)
        self.assertEqual(props["kz3_depth_only_primitives_occluders_left_out"], 1)
        self.assertEqual(props["kz3_degenerate_triangles_dropped"], 1)
        self.assertEqual(props["kz3_textures_written"], 3)
        self.assertEqual(props["kz3_shared_cores"], 1)

    def test_archive_matches_files(self):
        archive = os.path.join(self.data, "level.psarc")
        scene = quiet(kz3.read_level, archive, self.options(
            entry="LocalCachePS3/lumps/level.core", shared="lumps/shared.core",
            textures=os.path.join(self.out, "t2")))
        def strip(s):
            return [m["positions"] for m in s["meshes"]], [o["name"] for o in s["objects"]]
        self.assertEqual(strip(scene), strip(self.scene))
        self.assertEqual(len(scene["textures"]), 3)

    def test_without_textures_or_shared(self):
        scene = quiet(kz3.read_level, self.core, {"rtti": self.rtti})
        schema.validate(scene)
        self.assertEqual(scene["textures"], [])
        root = scene["objects"][0]["properties"]
        self.assertEqual(root["kz3_external_references_not_resolved"], 2)
        rock = next(m for m in scene["materials"] if m["name"] == "rock")
        self.assertEqual(rock["properties"]["kz3_samplers"], "inSampler0,inSampler1,inSampler_LM")

    def test_empty_texture_folder_is_none(self):
        # "--option textures=" wrote the textures into the current folder, the game's own if the CLI ran there.
        readers = registry.Registry()
        registry.load_formats(target=readers)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.data)
        before = sorted(os.listdir(self.data))
        scene = quiet(registry.run_reader, readers.get("kz3.level"), self.core, self.options(textures=""))
        self.assertEqual(sorted(os.listdir(self.data)), before)
        self.assertEqual(scene["textures"], [])

    def test_occluders_option(self):
        scene = self.read(occluders="1")
        self.assertEqual(len(next(m for m in scene["meshes"] if m["name"] == "sheet")["faces"]), 2)


class StrictTest(Kz3Case):
    """Each planted fault must stop the reader with a FormatError that names it (a SchemaError: exit code 2)."""

    def fails(self, expect, path=None, **extra):
        with self.assertRaises(rttibin.FormatError) as caught:
            self.read(path, **extra)
        self.assertIsInstance(caught.exception, schema.SchemaError)
        self.assertIn(expect, str(caught.exception))

    def test_magic(self):
        data = bytearray(fx.build()["level.core"])
        data[0:1] = b"X"
        self.rewrite("level.core", bytes(data))
        self.fails("not an RTTIBin<1.73> file")

    def test_truncated(self):
        self.rewrite("level.core", fx.build()["level.core"][:-1])
        self.fails("level.core")

    def test_trailing_bytes(self):
        self.rewrite("level.core", fx.build()["level.core"] + b"\0")
        self.fails("1 bytes left")

    def test_stored_length(self):
        data = bytearray(fx.build()["level.core"])
        # Lengthen the stored length of the last object (an instance, so no payload absorbs the difference).
        core = rttibin.Core(bytes(data), rttibin.Schema(fx.schema()))
        table = b"".join(i + struct.pack(">I", n) for i, n in core.ids)
        start = bytes(data).find(table)
        self.assertGreater(start, 0)
        struct.pack_into(">I", data, start + len(table) - 4, core.ids[-1][1] + 1)
        self.rewrite("level.core", bytes(data))
        self.fails("stored length")

    def test_damaged_archive_sizes(self):
        # A size that is far too large is refused before it is read: a read allocates what it asks for, up to 4 GB.
        path = os.path.join(self.data, "level.psarc")
        with open(path, "rb") as f:
            data = bytearray(f.read())
        struct.pack_into(">I", data, 12, 64 << 20)
        self.rewrite("level.psarc", bytes(data))
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        self.fails("the table of contents runs past the end", path=path, entry="level.core")
        self.assertLess(tracemalloc.get_traced_memory()[1], 16 << 20)
        fx.write(self.data)
        archive = sources.Psarc(path)
        self.addCleanup(archive.close)
        archive.block_size = 64 << 20              # a stored size of 0 means a whole block
        archive.blocks = [0] * len(archive.blocks)
        tracemalloc.reset_peak()
        with self.assertRaisesRegex(rttibin.FormatError, "runs past the end of the archive"):
            archive.read(1)
        self.assertLess(tracemalloc.get_traced_memory()[1], 16 << 20)

    def archive(self, blocks, rows):
        """An open archive of these stored blocks, 64 bytes each unpacked, and entries: rows of (first block, size)."""
        names = "\n".join(str(i) for i in range(len(rows))).encode()
        blocks, rows = [names] + blocks, [(0, len(names))] + [(first + 1, size) for first, size in rows]
        start = 32 + 30 * len(rows) + len(blocks)
        data = struct.pack(">4sHH4sIIIII", b"PSAR", 1, 4, b"zlib", start, 30, len(rows), 64, 1)
        for first, size in rows:
            data += bytes(16) + struct.pack(">I", first) + size.to_bytes(5, "big")
            data += (start + sum(map(len, blocks[:first]))).to_bytes(5, "big")
        table = bytes(len(b) if len(b) != 64 else 0 for b in blocks)
        self.rewrite("blocks.psarc", data + table + b"".join(blocks))
        archive = sources.Psarc(os.path.join(self.data, "blocks.psarc"))
        self.addCleanup(archive.close)
        return archive

    def test_damaged_archive_block(self):
        # A compressed block that doesn't unpack is damage. Its raw bytes were once taken as the data, so a damaged
        # .corestream gave a wrong texture or mesh without a word.
        path = os.path.join(self.data, "level.psarc")
        with open(path, "rb") as f:
            good = f.read()
        whole = sources.Psarc(path)
        whole.close()
        damaged = 0
        for index in range(1, len(whole.entries)):
            block, left, at = whole.entries[index]
            while left > 0:
                stored, want = whole.blocks[block] or whole.block_size, min(whole.block_size, left)
                if stored != want:
                    data = bytearray(good)
                    data[at + stored // 2] ^= 0x10
                    self.rewrite("level.psarc", bytes(data))
                    with self.subTest(entry=whole.names[index], block=block):
                        self.fails("damaged block", path=path, entry="level.core", shared="shared.core")
                    damaged += whole.names[index].endswith("stream")
                block, left, at = block + 1, left - want, at + stored
        self.assertGreater(damaged, 0)

    def test_archive_block_of_the_wrong_length(self):
        for name, block in (("short", zlib.compress(bytes(40))), ("long", zlib.compress(bytes(80))),
                            ("very long", zlib.compress(bytes(1 << 17))), ("cut", zlib.compress(bytes(64))[:-1]),
                            ("raw, but too short", bytes(40))):
            with self.subTest(name):
                self.assertLess(len(block), 256)
                archive = self.archive([block], [(0, 64)])
                tracemalloc.start()
                self.addCleanup(tracemalloc.stop)
                with self.assertRaisesRegex(rttibin.FormatError, "entry 1: damaged block"):
                    archive.read(1)
                self.assertLess(tracemalloc.get_traced_memory()[1], 1 << 16)    # unpacked no further than needed
                tracemalloc.stop()

    def test_entries_that_share_blocks(self):
        # Archives store equal data once: two entries name the same blocks, or one a run inside the other's.
        parts = [bytes([n]) * 64 for n in range(4)] + [b"tail"]
        blocks = [zlib.compress(p) for p in parts[:3]] + parts[3:]
        whole = b"".join(parts)
        rows = [(0, len(whole)), (0, len(whole)), (1, 128), (3, len(whole) - 192)]
        archive = self.archive(blocks, rows)
        self.assertEqual([archive.read(i) for i in (1, 2, 3, 4)], [whole, whole, whole[64:192], whole[192:]])
        blocks[2] = blocks[2][:-1] + bytes([blocks[2][-1] ^ 1])      # one block of three entries, not of the fourth
        archive = self.archive(blocks, rows)
        for index in (1, 2, 3):
            with self.assertRaisesRegex(rttibin.FormatError, f"entry {index}: damaged block"):
                archive.read(index)
        self.assertEqual(archive.read(4), whole[192:])

    def test_manifest_names_a_file_the_archive_lacks(self):
        path = os.path.join(self.data, "level.psarc")
        with open(path, "wb") as f:
            f.write(fx.psarc({"a.core\nlevel.core": b"x"}))    # two names for one entry
        self.fails("the manifest names more files than the archive has", path=path, entry="level.core")

    def test_schema_without_a_member_the_level_needs(self):
        rtti = fx.schema()
        effect = next(c for c in rtti["classes"] if c["name"] == "PrimitiveResource")
        for member in effect["members"]:
            if member["name"] == "StartIndex":
                member["name"] = "Start"
        with open(self.rtti, "w") as out:
            json.dump(rtti, out)
        self.fails("no member 'StartIndex'")

    def test_schema_with_a_member_of_another_type(self):
        # A type the schema knows, in the wrong place: the core decodes, or not, but the read never ends in a traceback.
        types = ("float", "int", "uint8", "String", "FVector3", "ECull", "Texture*", "FVector3[]")
        shared, wrong = os.path.join(self.data, "shared.core"), 0
        for c, cls in enumerate(fx.schema()["classes"]):
            for m, member in enumerate(cls["members"]):
                for name in types:
                    rtti = fx.schema()
                    rtti["classes"][c]["members"][m]["type"] = name
                    with open(self.rtti, "w") as out:
                        json.dump(rtti, out)
                    try:
                        quiet(kz3.read_level, self.core, {"rtti": self.rtti, "shared": shared})
                    except schema.SchemaError as error:
                        self.assertNotIn("\n", str(error))
                        wrong += "has another type" in str(error)
                    except Exception as error:
                        raise AssertionError(f"{cls['name']}.{member['name']} as {name}: {error!r}") from error
        self.assertGreater(wrong, 0)

    def test_damaged_schema(self):
        # The schema is a file like any other: a wrong shape is refused in one line, not a KeyError or a TypeError.
        def cls(rtti, name="FVector3"):
            return next(c for c in rtti["classes"] if c["name"] == name)

        def member(rtti):
            return cls(rtti)["members"][0]
        cases = [
            ("classes: a number", lambda r: r["classes"].append(7), "classes[27]"),
            ("class: no name", lambda r: r["classes"][0].pop("name"), "classes[0]"),
            ("class: a list as name", lambda r: r["classes"][0].update(name=[]), "classes[0]"),
            ("types: a list", lambda r: r.update(types=[1]), "'types'"),
            ("bases: missing", lambda r: cls(r).pop("bases"), "class 'FVector3'"),
            ("bases: a number", lambda r: cls(r).update(bases=3), "class 'FVector3'"),
            ("bases: a list in it", lambda r: cls(r).update(bases=[[]]), "class 'FVector3'"),
            ("base_words: null", lambda r: cls(r).update(base_words=None), "class 'FVector3'"),
            ("base_words: not pairs", lambda r: cls(r).update(base_words=[1]), "class 'FVector3'"),
            ("base_words: a text offset",
             lambda r: cls(r).update(base_words=[["RTTIObject", "8"]]), "class 'FVector3'"),
            ("members: missing", lambda r: cls(r).pop("members"), "class 'FVector3'"),
            ("members: null", lambda r: cls(r).update(members=None), "class 'FVector3'"),
            ("member: a text", lambda r: cls(r)["members"].append("W"), "class 'FVector3'"),
            ("member: no type", lambda r: member(r).pop("type"), "class 'FVector3'"),
            ("member: a number as type", lambda r: member(r).update(type=4), "class 'FVector3'"),
            ("member: a list as name", lambda r: member(r).update(name=[]), "class 'FVector3'"),
            ("member: a text as flags", lambda r: member(r).update(flags="0"), "class 'FVector3'"),
            ("class size: a text", lambda r: cls(r).update(size="12"), "class 'FVector3'"),
            ("type: a list", lambda r: r["types"].update(ECull=[1]), "type 'ECull'"),
            ("type size: a list", lambda r: r["types"]["ECull"].update(size=[1]), "type 'ECull'"),
            ("type values: a list", lambda r: r["types"]["ECull"].update(values=[1]), "type 'ECull'"),
            ("raw type without a size", lambda r: r["types"].update(ECull={"kind": "0x01"}), "type 'ECull'"),
            ("raw type of a negative size",
             lambda r: r["types"].update(ECull={"kind": "0x01", "size": -1}), "type 'ECull'"),
            ("enum of a wrong size over two lines", lambda r: (member(r).update(type="a\nb"), r["types"].update(
                {"a\nb": {"kind": "0x0404", "size": 3}})), "unexpected size"),
            ("unknown type over two lines", lambda r: member(r).update(type="a\nb"), "unknown type"),
            ("a class inside itself",
             lambda r: cls(r)["members"].insert(0, {"name": "Self", "type": "FVector3", "flags": 0}),
             "nest"),
        ]
        for name, damage, expect in cases:
            with self.subTest(name):
                rtti = fx.schema()
                damage(rtti)
                with open(self.rtti, "w") as out:
                    json.dump(rtti, out)
                with self.assertRaises(rttibin.FormatError) as caught:
                    self.read()
                self.assertIn(expect, str(caught.exception))
                self.assertNotIn("\n", str(caught.exception))

    def test_unused_schema_entries_are_not_checked(self):
        # A real schema has about 2,000 classes; only what the level uses has to be right.
        want = self.read()
        rtti = fx.schema()
        rtti["classes"].append({"name": "Unused", "bases": 3, "members": None})
        rtti["types"]["EUnused"] = [1]
        next(c for c in rtti["classes"] if c["name"] == "FVector3")["size"] = None
        with open(self.rtti, "w") as out:
            json.dump(rtti, out)
        self.assertEqual(self.read(textures=os.path.join(self.out, "textures"))["meshes"], want["meshes"])

    def test_unknown_class(self):
        rtti = fx.schema()
        rtti["classes"] = [c for c in rtti["classes"] if c["name"] != "LodMeshResource"]
        with open(self.rtti, "w") as out:
            json.dump(rtti, out)
        self.fails("class 'LodMeshResource' is not in the RTTI schema")

    def test_missing_schema(self):
        with self.assertRaises(rttibin.FormatError) as caught:
            quiet(kz3.read_level, self.core, {})
        self.assertIn("needs the RTTI schema", str(caught.exception))

    def test_textures_inside_input_folder(self):
        self.fails("outside the input's folder", textures=os.path.join(self.data, "tex"))

    def test_archive_needs_entry(self):
        self.fails("needs --option entry", path=os.path.join(self.data, "level.psarc"))

    def test_encrypted_archive(self):
        path = os.path.join(self.data, "level.psarc")
        with open(path, "rb") as f:
            data = bytearray(f.read())
        struct.pack_into(">I", data, 28, 4)
        self.rewrite("level.psarc", bytes(data))
        self.fails("encrypted", path=path, entry="level.core")

    def test_missing_corestream(self):
        os.remove(os.path.join(self.data, "level.corestream"))
        self.fails("no .corestream")


class PayloadTest(unittest.TestCase):
    """The payload decoders on their own, with planted faults."""

    def test_vertex_extent(self):
        blob = fx.vertex_array(1, [(33, 12, [(0, 0, 2, 3)])], struct.pack(">fff", 1, 2, 3))
        self.assertEqual(geometry.decode_vertices(blob).attributes[0], [(1.0, 2.0, 3.0)])
        with self.assertRaisesRegex(rttibin.FormatError, "header describes"):
            geometry.decode_vertices(blob[:-1])

    def test_element_past_stride(self):
        blob = fx.vertex_array(1, [(33, 8, [(0, 0, 2, 3)])], bytes(8))
        with self.assertRaisesRegex(rttibin.FormatError, "runs past its stride"):
            geometry.decode_vertices(blob)

    def test_unknown_storage(self):
        blob = fx.vertex_array(1, [(33, 12, [(0, 0, 9, 3)])], bytes(12))
        with self.assertRaisesRegex(rttibin.FormatError, "unknown vertex storage 9"):
            geometry.decode_vertices(blob)

    def test_packed_normal(self):
        word = fx.dec3n(0.5, -0.25, 1.0)
        x, y, z = geometry._dec3n(word)
        self.assertAlmostEqual(x, 0.5, places=2)
        self.assertAlmostEqual(y, -0.25, places=2)
        self.assertAlmostEqual(z, 1.0, places=2)

    def test_index_array(self):
        blob = fx.index_array([0, 1, 2])(0)
        self.assertEqual(geometry.decode_indices(blob, len(blob)), ((0, 1, 2), 0))
        flagged = blob[:4] + struct.pack(">I", 0x81) + blob[8:]
        self.assertEqual(geometry.decode_indices(flagged, len(flagged)), ((0, 1, 2), 0x80))
        bad = blob[:4] + struct.pack(">I", 5) + blob[8:]
        with self.assertRaisesRegex(rttibin.FormatError, "topology 5"):
            geometry.decode_indices(bad, len(bad))
        with self.assertRaisesRegex(rttibin.FormatError, "runs past"):
            geometry.decode_indices(blob[:-2], len(blob) - 2)

    def test_texture_layouts(self):
        chain = fx.dxt_chain(20, 8, 8, 4)
        full = sum(map(len, chain))
        blob = fx.texture_header(20, 8, 8, 4, full) + b"".join(chain)
        info, reason = textures.parse(blob, full)
        self.assertIsNone(reason)
        self.assertFalse(info.streamed)
        self.assertEqual(textures.top_level(info, blob, None), chain[0])
        self.assertEqual(textures.parse(blob[:-1], full)[1], "texture payload size differs from its header")
        wrong = fx.texture_header(20, 8, 8, 4, full + 8) + b"".join(chain)
        self.assertEqual(textures.parse(wrong, full)[1], "texture chain size differs from its header")
        rgba = fx.texture_header(6, 8, 8, 1, 256) + bytes(256)
        self.assertEqual(textures.parse(rgba, 256)[1], "texture format RGBA_8888")

    def test_transform_rejects(self):
        from spindle.formats.kz3 import level
        with self.assertRaisesRegex(rttibin.FormatError, "zero scale"):
            level.transform(fx.matrix([(0, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)]))
        t, r, s, sheared = level.transform(fx.matrix([(1, 0, 0, 0), (0.5, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)]))
        self.assertTrue(sheared)
        t, r, s, sheared = level.transform(fx.matrix([(-1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)]))
        self.assertEqual(s, [-1.0, 1.0, 1.0])
        self.assertFalse(sheared)


class TextureFolderTest(Kz3Case):
    """The textures folder may hold other files: the reader names its files after the level, reuses a file that
    already holds the same bytes and never overwrites one that holds anything else."""

    def folder(self, name):
        return os.path.join(self.out, name)

    def snapshot(self, folder):
        out = {}
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), "rb") as f:
                out[name] = f.read()
        return out

    def names(self):
        """The file names a read writes, learnt from a read into a folder of its own."""
        scene = self.read(textures=self.folder("probe"))
        return [os.path.basename(t["path"]) for t in scene["textures"]]

    def refused(self, **extra):
        with self.assertRaises(rttibin.FormatError) as caught:
            self.read(**extra)
        self.assertIn("already exists", str(caught.exception))

    def test_unrelated_file_is_never_overwritten(self):
        target = self.folder("textures")
        os.makedirs(target)
        planted = os.path.join(target, self.names()[0])
        with open(planted, "wb") as f:
            f.write(b"the player's own file")
        self.refused(textures=target)
        with open(planted, "rb") as f:
            self.assertEqual(f.read(), b"the player's own file")

    def test_rebuild_reuses_its_files_and_keeps_edits(self):
        target = self.folder("textures")
        first = self.snapshot(os.path.dirname(self.read(textures=target)["textures"][0]["path"]))
        self.assertEqual(len(first), 3)
        self.read(textures=target)  # the same bytes again: reused, not an error
        self.assertEqual(self.snapshot(target), first)
        edited = os.path.join(target, sorted(first)[0])
        with open(edited, "ab") as f:
            f.write(b"touched up")
        self.refused(textures=target)
        self.assertEqual(self.snapshot(target)[sorted(first)[0]], first[sorted(first)[0]] + b"touched up")

    def test_two_levels_share_a_folder(self):
        core = fx.build()["level.core"]
        base = bytes(range(32))  # the top level of the level's own 8x8 DXT1 texture
        self.assertEqual(core.count(base), 1)
        other = core.replace(base, bytes(range(100, 132)))
        self.rewrite("other.core", other)
        self.rewrite("other.corestream", fx.build()["level.corestream"])
        target = self.folder("textures")
        self.read(textures=target)
        first = self.snapshot(target)
        scene = self.read(path=os.path.join(self.data, "other.core"), textures=target)
        both = self.snapshot(target)
        self.assertEqual({n: both[n] for n in first}, first)
        self.assertEqual(len(both), 6)
        with open(scene["textures"][0]["path"], "rb") as f:
            self.assertEqual(f.read()[128:], bytes(range(100, 132)))
        # Must fail: a different level of the same name (another folder, other pixels) is refused, not mixed in.
        elsewhere = os.path.join(self.tmp.name, "elsewhere")
        os.makedirs(elsewhere)
        for name, data in (("level.core", other), ("level.corestream", fx.build()["level.corestream"])):
            with open(os.path.join(elsewhere, name), "wb") as f:
                f.write(data)
        self.refused(path=os.path.join(elsewhere, "level.core"), textures=target)
        self.assertEqual(self.snapshot(target), both)


class BoundsTest(Kz3Case):
    def test_primitive_outside_its_box_is_left_out(self):
        rtti = fx.schema()
        files = fx.build(rtti)
        core = rttibin.decode(files["level.core"], rttibin.Schema(rtti))
        quad = next(o for o in core.objects if o.cls == "StaticMeshResource" and not o["Name"])
        # Shrink the quad's box in the file: the box floats follow its (empty) Name index and NameIsIdentifier.
        data = bytearray(files["level.core"])
        old = struct.pack(">ffffff", 0, 0, -0.1, 2, 2, 0.1)
        at = bytes(data).find(old)
        self.assertGreater(at, 0)
        struct.pack_into(">ffffff", data, at, 0, 0, -0.1, 1, 1, 0.1)
        self.rewrite("level.core", bytes(data))
        scene = self.read()
        props = scene["objects"][0]["properties"]
        self.assertEqual(props["kz3_primitives_outside_their_bounding_box_not_read"], 1)
        self.assertNotIn("crate_1", [o["name"] for o in scene["objects"]])
        self.assertIsNotNone(quad)



class GuardTest(Kz3Case):
    """Guards inside the level builder, planted on the decoded objects (added in review)."""

    def level(self):
        from spindle.formats.kz3 import level
        with open(self.core, "rb") as f:
            core = rttibin.decode(f.read(), rttibin.Schema(self.rtti))

        def stream():
            with open(os.path.join(self.data, "level.corestream"), "rb") as f:
                return f.read()
        return core, level.Level([level.LoadedFile("f0", "level.core", core, stream)])

    def test_indices_past_the_vertex_array(self):
        core, lvl = self.level()
        prim = next(o for o in core.objects if o.cls == "RenderingPrimitiveResource" and o["EndIndex"] == 9)
        prim.values["IndexOffset"] = 2  # the quad's last index (3) now names vertex 5 of 0..4
        with self.assertRaisesRegex(rttibin.FormatError, "reach past the vertex array"):
            quiet(lvl.build, "x")

    def test_index_range(self):
        core, lvl = self.level()
        prim = next(o for o in core.objects if o.cls == "RenderingPrimitiveResource" and o["EndIndex"] == 9)
        prim.values["EndIndex"] = 8
        with self.assertRaisesRegex(rttibin.FormatError, "index range"):
            quiet(lvl.build, "x")

    def test_lod_cycle(self):
        core, lvl = self.level()
        lod = next(o for o in core.objects if o.cls == "LodMeshResource")
        lod.values["Meshes"][0]["Mesh"] = {"ref": lod.index}
        with self.assertRaisesRegex(rttibin.FormatError, "nest too deeply"):
            quiet(lvl.build, "x")

class RegistryTest(unittest.TestCase):
    def test_registered(self):
        reg = registry.Registry()
        self.assertIn("kz3", registry.load_formats(target=reg))
        reader = reg.get("kz3.level")
        self.assertTrue(reader.matches("x/level.core") and reader.matches("data_ps3.psarc"))
        self.assertIn("rtti", reader.options)


if __name__ == "__main__":
    unittest.main()
