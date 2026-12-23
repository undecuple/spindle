"""Pure-Python tests of the neutral schema and the reader registry. Run: python3 -m unittest discover -s tests"""
import ast
import copy
import json
import os
import re
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import fixture  # noqa: E402
from spindle.core import registry, schema  # noqa: E402


class SchemaTest(unittest.TestCase):
    def setUp(self):
        self.scene = fixture.scene()

    def test_fixture_is_valid(self):
        self.assertIs(schema.validate(self.scene), self.scene)

    def test_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "scene.json")
            with open(path, "w", encoding="utf-8") as stream:
                json.dump(self.scene, stream)
            self.assertEqual(schema.load(path), self.scene)
            # Not JSON, cut off, not UTF-8, a number Python refuses to convert, and nesting past the parser's limit.
            for name, data in (("text", b"scene"), ("cut", b'{"schema": '), ("empty", b""), ("utf-16", b"\xff\xfe{\0"),
                               ("number", b'{"version": ' + b"9" * 5000 + b"}"), ("nested", b"[" * 200000)):
                with self.subTest(name):
                    with open(path, "wb") as stream:
                        stream.write(data)
                    with self.assertRaises(schema.SchemaError) as caught:
                        schema.load(path)
                    self.assertIn("scene.json: not a scene file", str(caught.exception))
                    self.assertNotIn("\n", str(caught.exception))
            with self.assertRaises(FileNotFoundError):
                schema.load(os.path.join(tmp, "missing.json"))

    def test_minimal_scene(self):
        schema.validate({"schema": schema.SCHEMA, "version": 1})

    def broken(self, change, expect):
        scene = copy.deepcopy(self.scene)
        change(scene)
        with self.assertRaises(schema.SchemaError) as caught:
            schema.validate(scene)
        self.assertIn(expect, str(caught.exception))

    def test_rejections(self):
        cases = [
            (lambda s: s.update(version=2), "scene:"),
            (lambda s: s["units"].update(up="X"), "units.up"),
            (lambda s: s["meshes"][0]["faces"].append([0, 0, 1]), "meshes[0].faces[6]"),
            (lambda s: s["meshes"][0]["faces"].append([0, 1, 99]), "meshes[0].faces[6]"),
            (lambda s: s["meshes"][0]["faces"].append([0, 1, [2]]), "meshes[0].faces[6]"),
            (lambda s: s["meshes"][0]["faces"].append([0, 1, {}]), "meshes[0].faces[6]"),
            (lambda s: s["meshes"][0]["normals"].pop(), "meshes[0].normals"),
            (lambda s: s["meshes"][0]["uvs"][0].append([0, 0]), "meshes[0].uvs[0]"),
            (lambda s: s["meshes"][0]["face_materials"].__setitem__(0, 7), "meshes[0].face_materials[0]"),
            (lambda s: s["meshes"][1]["skin"]["joints"][0].__setitem__(0, 3), "meshes[1].skin.joints[0]"),
            (lambda s: s["meshes"][1]["skin"]["weights"][0].__setitem__(0, -1), "meshes[1].skin.weights[0]"),
            (lambda s: s["materials"][0].update(roughness=2), "materials[0].roughness"),
            (lambda s: s["materials"][2].update(alpha_mode="HASHED"), "materials[2].alpha_mode"),
            (lambda s: s["materials"][0].update(base_color_texture=5), "materials[0].base_color_texture"),
            (lambda s: s["skeletons"][0]["bones"][0].update(parent=1), "bones[0].parent"),
            (lambda s: s["skeletons"][0]["bones"][2].update(name="mid"), "duplicate bone name"),
            (lambda s: s["skeletons"][0]["bones"][1].update(matrix=[[1, 0, 0]]), "bones[1].matrix"),
            (lambda s: s["animations"][0]["tracks"][0].update(bone="nose"), "tracks[0].bone"),
            (lambda s: s["animations"][0]["tracks"][0].update(bone=["mid"]), "tracks[0].bone"),
            (lambda s: s["animations"][0]["tracks"][0].update(frames=[1, 1, 30]), "strictly increasing"),
            (lambda s: s["animations"][0]["tracks"][0]["rotation"].pop(), "tracks[0].rotation"),
            (lambda s: s["objects"][0].update(skeleton=0), "at most one of"),
            (lambda s: s["objects"][4].update(armature=0), "objects[4].armature"),
            (lambda s: s["objects"][0].update(parent=3), "objects[0].parent"),
            (lambda s: s["objects"][0].update(properties={"x": [1]}), "objects[0].properties"),
            (lambda s: s["textures"][0].update(colorspace="Linear"), "textures[0].colorspace"),
            (lambda s: s["meshes"][0].update(name=""), "meshes[0]"),
            (lambda s: s["materials"][2].update(alpha_compare="LESS"), "materials[2].alpha_compare"),
            (lambda s: s["materials"][0]["textures"][0].update(wrap_t="BORDER"), "textures[0].wrap_t"),
            (lambda s: s["materials"][0]["textures"][0].update(role="glow"), "textures[0].role"),
            (lambda s: s["materials"][0]["textures"][0].update(uv=8), "textures[0].uv"),
            (lambda s: s["materials"][0]["textures"][0].update(texture=9), "textures[0].texture"),
            (lambda s: s["materials"][0]["textures"].append({"texture": 1, "role": "emission"}), "only one emission"),
            (lambda s: s["materials"][0]["textures"].append({"texture": 0, "role": "base_color"}), "base_color_texture"),
            (lambda s: s["materials"][4].update(depth_write="no"), "materials[4].depth_write"),
            (lambda s: s["materials"][4]["blend"].update(mode="SCREEN"), "materials[4].blend"),
            (lambda s: s["materials"][4].update(blend={"mode": "CUSTOM", "src": "ONE"}), "CUSTOM needs"),
            (lambda s: s["meshes"][0].update(color_space="Linear"), "meshes[0].color_space"),
            (lambda s: s["meshes"][0].update(color_scale=0), "meshes[0].color_scale"),
            (lambda s: s["meshes"][1]["skin"]["weights"][0].__setitem__(0, 1.5), "must be 0 to 1"),
            (lambda s: s["objects"][1]["colors"].pop(), "objects[1].colors"),
            (lambda s: s["objects"][1]["colors"][0].__setitem__(0, 2), "objects[1].colors"),
            (lambda s: s["objects"][1].update(instance_colors="bake"), "objects[1].instance_colors"),
            (lambda s: s["objects"][5]["camera"].update(yfov=4), "objects[5].camera.yfov"),
            (lambda s: s["objects"][5]["camera"].update(znear=300), "objects[5].camera"),
            (lambda s: s["objects"][5].update(mesh=0), "at most one of"),
            (lambda s: s["animations"][2].update(skeleton=0), "exactly one of"),
            (lambda s: s["animations"][2].update(object=3), "animations[2].object"),
            (lambda s: s["animations"][2]["tracks"][0].update(bone="root"), "have no bone"),
        ]
        for change, expect in cases:
            with self.subTest(expect=expect):
                self.broken(change, expect)

    def test_messages_are_one_line(self):
        self.scene["objects"][4].update(name="two\nlines", armature=0)
        with self.assertRaises(schema.SchemaError) as caught:
            schema.validate(self.scene)
        self.assertIn('"two lines"', str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))

    def test_skinned_mesh_needs_a_compatible_armature(self):
        """A skinned mesh object without its armature would build vertex groups with no armature modifier and
        export with no skin, no JOINTS_0 and no WEIGHTS_0: validation refuses it, naming the object."""
        def short_rig(s):
            # A second skeleton without "tip", which the column's weights name, and a rig using it.
            s["skeletons"].append({"name": "short", "bones": copy.deepcopy(s["skeletons"][0]["bones"][:2])})
            s["objects"].append({"name": "short_rig", "skeleton": 1})
            s["objects"].append({"name": "column.short", "mesh": 1, "armature": 6})

        cases = [
            (lambda s: s["objects"][4].pop("armature"), ["objects[4].armature", '"column"', "skinned mesh",
                                                          "meshes[1]", "skeletons[0]"]),
            (lambda s: s["objects"][4].update(armature=None), ["objects[4].armature", '"column"', "skinned mesh"]),
            (lambda s: s["objects"][4].update(armature=0), ["objects[4].armature", "objects[0]", "not an armature"]),
            (short_rig, ["objects[7].armature", '"column.short"', "skeletons[1]", "lacks", "tip"]),
        ]
        for change, expects in cases:
            with self.subTest(expect=expects[0]):
                scene = copy.deepcopy(self.scene)
                change(scene)
                with self.assertRaises(schema.SchemaError) as caught:
                    schema.validate(scene)
                for expect in expects:
                    self.assertIn(expect, str(caught.exception))

    def test_unskinned_and_bound_meshes_still_pass(self):
        scene = copy.deepcopy(self.scene)
        scene["objects"].append({"name": "column.2", "mesh": 1, "armature": 3, "translation": [1, 0, 0]})
        scene["objects"].append({"name": "crate.3", "mesh": 0})
        self.assertIs(schema.validate(scene), scene)


class TextureFileTest(unittest.TestCase):
    """schema.check_textures: every texture file a scene names is a readable regular file, checked before a build."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        fixture.write(self.folder.name)
        self.scene = fixture.scene()

    def refused(self, path, expect):
        self.scene["textures"][1]["path"] = path
        with self.assertRaises(schema.SchemaError) as caught:
            schema.check_textures(schema.validate(self.scene), self.folder.name)
        message = str(caught.exception)
        for words in expect:
            self.assertIn(words, message)
        self.assertNotIn("\n", message)
        return message

    def test_fixture_files_pass(self):
        self.assertIs(schema.check_textures(self.scene, self.folder.name), self.scene)

    def test_missing_file_names_it_and_its_slots(self):
        message = self.refused("gone.png", ['textures[1] "detail"', os.path.join(self.folder.name, "gone.png"),
                                            "no such file"])
        # texture 1 is used through two named slots of the fixture's first material
        self.assertIn('materials[0] "checker" textures[0] "glow map" (emission)', message)
        self.assertIn('textures[1] "ao" (occlusion)', message)

    def test_absolute_path_and_shorthand_user(self):
        self.scene["materials"][0]["textures"] = []
        self.scene["materials"][1]["textures"] = []
        self.scene["materials"][0]["normal_texture"] = 1
        message = self.refused(os.path.join(self.folder.name, "sub", "gone.png"), ["sub", "no such file"])
        self.assertIn('materials[0] "checker" normal_texture', message)

    def test_unused_texture_is_still_checked(self):
        for mat in self.scene["materials"]:
            mat["textures"] = [t for t in mat.get("textures", []) if t["texture"] != 1]
        self.refused("gone.png", ["no such file", "used by no material"])

    def test_many_users_are_shortened(self):
        self.scene["materials"][0]["textures"] = [{"texture": 1, "role": "other"} for _ in range(5)]
        self.refused("gone.png", ["textures[2] (other) and 2 more"])  # 5 users: the first 3 shown

    def test_folder_broken_link_and_special_file(self):
        os.makedirs(os.path.join(self.folder.name, "dir.png"))
        self.refused("dir.png", ["is a folder"])
        if hasattr(os, "symlink"):
            os.symlink(os.path.join(self.folder.name, "nowhere.png"), os.path.join(self.folder.name, "link.png"))
            self.refused("link.png", ["no such file"])
        if hasattr(os, "mkfifo"):  # opening a FIFO would wait for a writer: it is refused without being opened
            os.mkfifo(os.path.join(self.folder.name, "pipe.png"))
            self.refused("pipe.png", ["is not a regular file"])

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() != 0, "POSIX permissions, not root")
    def test_unreadable_file(self):
        locked = os.path.join(self.folder.name, "locked.png")
        fixture.png(locked)
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o644)
        self.refused("locked.png", ["locked.png", "can't be read (Permission denied)"])


class RegistryTest(unittest.TestCase):
    def reader(self, **extra):
        values = dict(id="demo.level", title="demo", label="Demo level", read=lambda path, options: {},
                      extensions=(".lvl",))
        values.update(extra)
        return registry.Reader(**values)

    def test_add_get_and_match(self):
        reg = registry.Registry()
        reg.add(self.reader())
        self.assertEqual(reg.get("demo.level").label, "Demo level")
        self.assertEqual([r.id for r in reg.for_path("/x/A.LVL")], ["demo.level"])
        self.assertEqual(reg.for_path("/x/a.bin"), [])
        reg.remove("demo.level")
        self.assertEqual(reg.all(), [])

    def test_rejections(self):
        reg = registry.Registry()
        reg.add(self.reader())
        for bad in (self.reader(), self.reader(id="Demo.Level"), self.reader(id="other.level"),
                    self.reader(id="demo.x", read=None)):
            with self.subTest(id=bad.id), self.assertRaises(registry.RegistryError):
                reg.add(bad)
        with self.assertRaises(registry.RegistryError) as caught:
            reg.get("demo.missing")
        self.assertIn("demo.level", str(caught.exception))

    def test_load_formats_discovers_packages(self):
        with tempfile.TemporaryDirectory() as root:
            pkg = os.path.join(root, "fakeformats")
            os.makedirs(os.path.join(pkg, "demo"))
            os.makedirs(os.path.join(pkg, "empty_folder"))      # no __init__.py: ignored
            open(os.path.join(pkg, "__init__.py"), "w").close()
            with open(os.path.join(pkg, "demo", "__init__.py"), "w") as stream:
                stream.write("from spindle.core.registry import Reader\n"
                             "def register_readers(r):\n"
                             "    r.add(Reader(id='demo.level', title='demo', label='Demo', read=lambda p, o: {}))\n")
            sys.path.insert(0, root)
            try:
                reg = registry.Registry()
                self.assertEqual(registry.load_formats("fakeformats", reg), ["demo"])
                self.assertEqual([r.id for r in reg.all()], ["demo.level"])
            finally:
                sys.path.remove(root)
                for name in [m for m in sys.modules if m.startswith("fakeformats")]:
                    del sys.modules[name]

    def test_plain_help_text_is_an_optional_option(self):
        reader = self.reader(options={"level": "level number"})
        self.assertEqual(reader.options["level"], registry.Option(help="level number"))
        self.assertEqual(registry.check_options(reader, "a.lvl", {}), {})

    def test_option_declarations_are_checked(self):
        bad = [{"Level": registry.Option()}, {"level": registry.Option(kind="path")},
               {"game": registry.Option(choices=("RC1",))}, {"game": registry.Option(choices=["rc1"])},
               {"game": registry.Option(choices=("rc1",), default="rc2")}, {"level": 3}]
        for options in bad:
            with self.subTest(options=options), self.assertRaises(registry.RegistryError):
                registry.Registry().add(self.reader(options=options))

    def test_check_options(self):
        reader = self.reader(options={
            "game": registry.Option("profile", required=True, choices=("rc1", "tods")),
            "entry": registry.Option("archive entry", required_for=(".PAK",)),
            "rtti": registry.Option("schema", required=True, env="DEMO_RTTI", kind="file"),
            "level": registry.Option("level number")})
        env = {}
        good = {"game": "RC1", "rtti": "r.json"}
        self.assertEqual(registry.check_options(reader, "a.lvl", good, env), good)
        # An empty value counts as not given, so the reader doesn't see it either.
        self.assertEqual(registry.check_options(reader, "a.lvl", {**good, "level": ""}, env), good)
        self.assertEqual(registry.option_problems(reader, "a.lvl", {"game": "tods"}, {"DEMO_RTTI": "r"}), [])
        cases = [
            ({"rtti": "r.json"}, "a.lvl", ["needs option game: one of rc1, tods"]),
            ({"game": "", "rtti": "r.json"}, "a.lvl", ["needs option game"]),
            ({"game": "rc9", "rtti": "r.json"}, "a.lvl", ["option game must be one of rc1, tods (got 'rc9')"]),
            ({"game": "rc1"}, "a.lvl", ["needs option rtti: schema"]),
            ({"game": "rc1", "rtti": "r"}, "x/a.pak", ["needs option entry (for .PAK inputs)"]),
            ({"game": "rc1", "rtti": "r", "levle": "2"}, "a.lvl", ["unknown option 'levle'"]),
            ({"game": "rc1", "rtti": "r", "level": 2}, "a.lvl", ["option level must be a string"]),
            ({}, "a.pak", ["needs option game", "needs option entry", "needs option rtti"]),
        ]
        for options, path, expect in cases:
            with self.subTest(options=options, path=path):
                problems = registry.option_problems(reader, path, options, env)
                self.assertEqual(len(problems), len(expect), problems)
                for problem, words in zip(sorted(problems), sorted(expect)):
                    self.assertIn(words, problem)
                with self.assertRaises(registry.OptionError) as caught:
                    registry.check_options(reader, path, options, env)
                self.assertTrue(str(caught.exception).startswith("demo.level: "))

    def test_run_reader(self):
        seen = []

        def read(path, options):
            seen.append(options)
            if options.get("level") == "bad":
                raise ValueError("Truncated header")
            if options.get("level") == "bug":
                raise KeyError("not a refusal")
            return {"schema": "spindle/scene", "version": 1}
        reader = self.reader(read=read, options={"level": registry.Option("level")})
        self.assertEqual(registry.run_reader(reader, "a.lvl", {"level": "1"})["version"], 1)
        with self.assertRaises(registry.OptionError):
            registry.run_reader(reader, "a.lvl", {"lvl": "1"})
        self.assertEqual(len(seen), 1, "the reader does not run when its options are wrong")
        with self.assertRaisesRegex(registry.ReaderError, "^demo.level: Truncated header$"):
            registry.run_reader(reader, "a.lvl", {"level": "bad"})
        with self.assertRaises(KeyError):  # anything else is a bug, not a refusal: it keeps its traceback
            registry.run_reader(reader, "a.lvl", {"level": "bug"})

    def test_real_readers_declare_their_required_options(self):
        reg = registry.Registry()
        registry.load_formats("spindle.formats", reg)
        for reader in reg.all():
            with self.subTest(reader=reader.id):
                self.assertTrue(all(isinstance(o, registry.Option) for o in reader.options.values()))
                if reader.title == "rc":
                    self.assertTrue(reader.options["game"].required and reader.options["game"].choices)
        kz3 = reg.get("kz3.level").options
        self.assertTrue(kz3["rtti"].required and kz3["rtti"].env == "SPINDLE_KZ3_RTTI")
        self.assertTrue(kz3["entry"].needed("x/data.PSARC") and not kz3["entry"].needed("x/level.core"))

    def test_real_formats_folder_loads(self):
        # Loading the real formats/ folder must succeed; each reader belongs to a loaded title package.
        reg = registry.Registry()
        loaded = registry.load_formats("spindle.formats", reg)
        self.assertLessEqual(set(loaded), {"kz2", "kz3", "rc"})
        self.assertTrue(all(r.title in loaded for r in reg.all()))
        self.assertIn("kz3", loaded)


class VersionTest(unittest.TestCase):
    """Every place that carries Spindle's version agrees: the add-on's bl_info, the extension manifest, and the
    newest released section of CHANGELOG.md with its compare link and the Unreleased link."""

    def read(self, *path):
        with open(os.path.join(os.path.dirname(HERE), *path), encoding="utf-8") as stream:
            return stream.read()

    def versions(self):
        info = None
        for node in ast.parse(self.read("spindle", "__init__.py")).body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "bl_info" for t in node.targets):
                info = ast.literal_eval(node.value)
        self.assertIsNotNone(info, "bl_info not found")
        manifest = re.search(r'^version\s*=\s*"([^"]+)"', self.read("spindle", "blender_manifest.toml"), re.M)
        changelog = re.findall(r"^## \[(\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", self.read("CHANGELOG.md"), re.M)
        return ".".join(map(str, info["version"])), manifest.group(1) if manifest else None, changelog

    def test_all_places_agree(self):
        addon, manifest, changelog = self.versions()
        self.assertEqual(addon, manifest, "bl_info and blender_manifest.toml differ")
        self.assertTrue(changelog, "CHANGELOG.md has no released section")
        self.assertEqual(addon, changelog[0], "the newest CHANGELOG section is not the add-on's version")

    def test_changelog_links_follow_the_version(self):
        addon, _, changelog = self.versions()
        text = self.read("CHANGELOG.md")
        base = "https://github.com/undecuple/spindle"
        self.assertIn(f"[Unreleased]: {base}/compare/v{addon}...HEAD", text)
        if len(changelog) > 1:
            self.assertIn(f"[{addon}]: {base}/compare/v{changelog[1]}...v{addon}", text)
        else:
            self.assertIn(f"[{addon}]: {base}/releases/tag/v{addon}", text)

    def test_changelog_dates_do_not_go_forward(self):
        dates = re.findall(r"^## \[\d+\.\d+\.\d+\] - (\d{4}-\d{2}-\d{2})$", self.read("CHANGELOG.md"), re.M)
        self.assertEqual(dates, sorted(dates, reverse=True))


if __name__ == "__main__":
    unittest.main()
