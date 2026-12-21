"""R&C readers keep machine-local paths out of what they export. No game data.

With no texture_dir each read decodes into a new temporary folder. Only the scene's texture paths (the reader's
hand-off to the build, never exported) may name it: two reads of the same synthetic source from separate temporary
roots must give the same scene otherwise, and no other value may hold an absolute or temporary path.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import rc_fixtures as fx  # noqa: E402
import test_rc_actors  # noqa: E402
import test_rc_hd_actors  # noqa: E402
import test_rc_hd_level  # noqa: E402
import test_rc_later_level  # noqa: E402
from spindle.core import schema  # noqa: E402
from spindle.formats import rc  # noqa: E402


def strings(value):
    """Every string in a JSON-like value, keys included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from strings(item)


def local_paths(value, *roots):
    """The strings in value that are absolute paths or name one of roots or a default texture folder."""
    return [s for s in strings(value)
            if os.path.isabs(s) or "ps3bt-rc-textures" in s or any(root in s for root in roots)]


def exported(scene):
    """The scene without its texture file paths: the part the build turns into glTF names, properties and extras."""
    scene = json.loads(json.dumps(scene))
    for texture in scene.get("textures", []):
        texture.pop("path", None)
    return scene


def hd_level(src, options):
    return rc.read_level(test_rc_hd_level.write_level(src, test_rc_hd_level.engine_blob(),
                                                      test_rc_hd_level.vram_blob()), {"game": "rc1", **options})


def hd_actor(src, options):
    engine = test_rc_hd_actors.with_resident(test_rc_hd_level.engine_blob(),
                                             [(5, test_rc_hd_actors.skinned()), (6, test_rc_hd_actors.rigid())])
    return rc.read_hd_actor(test_rc_hd_level.write_level(src, engine, test_rc_hd_level.vram_blob()),
                            {"game": "rc1", **options})


def later_level(src, options):
    folder = os.path.join(src, "prologue")
    os.makedirs(folder)
    path = fx.psarc(os.path.join(folder, "level_cached.psarc"),
                    [("lv/main.dat", test_rc_later_level.qfb_main()),
                     ("lv/vertices.dat", test_rc_later_level.qfb_vertices()),
                     ("lv/textures.dat", test_rc_later_level.textures_dat())])
    return rc.read_level(path, {"game": "qfb", **options})


def later_actor(src, options):
    folder = os.path.join(src, "lv")
    os.makedirs(folder)
    path = os.path.join(folder, "level_cached.psarc")
    test_rc_actors.cache(path)
    return rc.read_actor(path, {"game": "a4o", **options})


READERS = {"rc.level rc1": hd_level, "rc.hd_actor rc1": hd_actor, "rc.level qfb": later_level,
           "rc.actor a4o": later_actor}


class DefaultTextureFolderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def convert(self, read, root, **options):
        """Read the synthetic source under root/src; a default texture folder is made under root/tmp."""
        root = os.path.join(self.tmp.name, root)
        os.makedirs(os.path.join(root, "tmp"))
        with mock.patch.object(tempfile, "tempdir", os.path.join(root, "tmp")):
            scene = read(os.path.join(root, "src"), options)
        schema.validate(scene)
        return root, scene

    def test_two_default_reads_export_the_same_scene(self):
        for label, read in READERS.items():
            with self.subTest(reader=label):
                (root_a, a), (root_b, b) = (self.convert(read, f"{label} {n}".replace(" ", "_")) for n in "ab")
                # The default folders were separate temporary ones (with textures written into them).
                folders = {os.path.dirname(t["path"]) for t in a["textures"] + b["textures"]}
                self.assertTrue(a["textures"], "the fixture decodes textures")
                self.assertEqual(len(folders), 2)
                for folder in folders:
                    self.assertTrue(folder.startswith(os.path.join(root_a, "tmp", "ps3bt-rc-textures-"))
                                    or folder.startswith(os.path.join(root_b, "tmp", "ps3bt-rc-textures-")))
                self.assertEqual(local_paths(exported(a), root_a, root_b), [])
                self.assertEqual(json.dumps(exported(a), sort_keys=True), json.dumps(exported(b), sort_keys=True))

    def test_given_texture_dir_is_not_exported(self):
        # A given texture_dir is a path on the player's machine too: kept out of the export just the same.
        for label, read in READERS.items():
            with self.subTest(reader=label):
                name = label.replace(" ", "_")
                out = os.path.join(self.tmp.name, "given-" + name)
                root, scene = self.convert(read, name, texture_dir=out)
                self.assertTrue(all(t["path"].startswith(out + os.sep) for t in scene["textures"]))
                self.assertEqual(local_paths(exported(scene), root, out), [])
                self.assertNotIn("rc_texture_dir", scene["objects"][0]["properties"])

    # Must-fail control: the check finds a path planted in a property, so a clean result means something.
    def test_planted_path_is_found(self):
        root, scene = self.convert(hd_level, "planted")
        found = len(local_paths(exported(scene), root))
        scene["meshes"][0].setdefault("properties", {})["planted"] = os.path.join(root, "tmp", "x")
        self.assertEqual(len(local_paths(exported(scene), root)), found + 1)
        self.assertEqual(local_paths({"k": ["v", {"ps3bt-rc-textures-abc": 1}], "r": "rel/x", "m": "image/png"}),
                         ["ps3bt-rc-textures-abc"])
        # The scene comparison sees a changed value (the texture paths alone are left out of it).
        _, other = self.convert(hd_level, "planted_b")
        self.assertNotEqual(json.dumps(exported(scene), sort_keys=True), json.dumps(exported(other), sort_keys=True))


if __name__ == "__main__":
    unittest.main()
