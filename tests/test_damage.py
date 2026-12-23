"""Damaged input for every reader, without Blender: whatever is wrong with a file, the answer is a scene or a refusal in
one line (which the CLI reports with exit 2), never another error.

Each case starts from the synthetic input the reader's own tests use, damages a copy (a cut, a changed bit, an
extreme or a swapped number) and reads it. The damage comes from a fixed seed, so a run always tries the same files.
To try others, or more: SPINDLE_DAMAGE_SEED=7 SPINDLE_DAMAGE_COUNT=5000 python3 -m unittest tests.test_damage
It can't tell when damage gives a wrong scene without an error: each reader's own tests cover that.
"""
import copy
import io
import json
import os
import random
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import fixture  # noqa: E402
import kz3_fixture  # noqa: E402
import rc_fixtures as fx  # noqa: E402
import test_rc_actors as actors  # noqa: E402
import test_rc_hd_actors as hd_actors  # noqa: E402
import test_rc_hd_level as hd  # noqa: E402
import test_rc_later_level as later  # noqa: E402
import test_rc_tods as tods  # noqa: E402
from spindle.core import registry, schema  # noqa: E402
from spindle.formats.rc import binary  # noqa: E402

SEED = int(os.environ.get("SPINDLE_DAMAGE_SEED", "1"))
COUNT = int(os.environ.get("SPINDLE_DAMAGE_COUNT", "300"))      # damaged copies of each input
WORDS = (0, 1, 2, 0x7F, 0xFF, 0xFFFF, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0x7FC00000, 0x7F800000, 0x10000000)
VALUES = (None, True, 0, -1, 2 ** 70, 1e308, float("nan"), float("inf"), "", "x", "a\nb", [], {}, [[]], [None],
          {"a": 1})


def damaged(data, rng):
    """A copy of data with one kind of damage in one to four places."""
    data, kind = bytearray(data), rng.choice(("cut", "bit", "word", "word", "half", "swap"))
    if len(data) < 8 or kind == "cut":
        return bytes(data[:rng.randrange(len(data) + 1)])
    for _ in range(rng.choice((1, 1, 1, 2, 4))):
        a, b = (4 * rng.randrange(len(data) // 4) for _ in "ab")
        if kind == "bit":
            data[a + rng.randrange(4)] ^= 1 << rng.randrange(8)
        elif kind == "half":
            struct.pack_into(">H", data, a + 2 * rng.randrange(2), rng.choice(WORDS) & 0xFFFF)
        elif kind == "swap":
            data[a:a + 4], data[b:b + 4] = data[b:b + 4], data[a:a + 4]
        else:
            struct.pack_into(">I", data, a, rng.choice(WORDS + (len(data) - 1, len(data), len(data) + 1)))
    return bytes(data)


def places(value, path=()):
    """The path of every value inside a JSON value."""
    for key in value if isinstance(value, dict) else range(len(value)) if isinstance(value, list) else ():
        yield path + (key,)
        yield from places(value[key], path + (key,))


def misshapen(value, rng):
    """A copy of a JSON value with one value inside it replaced, by an odd one or by another of its own, or left out."""
    value = copy.deepcopy(value)
    paths = list(places(value))

    def parent(path):
        at = value
        for key in path[:-1]:
            at = at[key]
        return at
    path, other, kind = rng.choice(paths), rng.choice(paths), rng.random()
    if kind < 0.4:
        parent(path)[path[-1]] = copy.deepcopy(rng.choice(VALUES))
    elif kind < 0.8:
        parent(path)[path[-1]] = copy.deepcopy(parent(other)[other[-1]])
    else:
        del parent(path)[path[-1]]
    return value


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as stream:
        stream.write(data)
    return path


class DamageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readers = registry.Registry()      # its own: another test loads the shared one
        registry.load_formats(target=cls.readers)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = os.path.join(self.tmp.name, "game")
        self.textures = 0

    def survive(self, read, make):
        """read(make(rng)) for COUNT seeds: a value, or a refusal in one line. make(None) gives the undamaged input,
        which must read; some of the damaged ones must be refused, or the damage reaches nothing."""
        read(make(None))
        refused = 0
        for number in range(COUNT):
            source = make(random.Random(f"{SEED} {self.id()} {number}"))
            try:
                read(source)
            except (registry.RegistryError, schema.SchemaError) as error:
                refused += 1
                self.assertNotIn("\n", str(error), f"damage {number} of seed {SEED}")
                self.assertTrue(str(error).strip(), f"damage {number} of seed {SEED}")
            except Exception as error:
                raise AssertionError(f"damage {number} of seed {SEED}: {type(error).__name__}: {error}") from error
        self.assertGreater(refused, 0)

    def reader(self, name, textures="texture_dir", **options):
        """A function that runs the reader on a path, with a new texture folder outside the input each time."""
        def read(path):
            if textures:
                self.textures += 1
                options[textures] = os.path.join(self.tmp.name, f"textures{self.textures}")
            with redirect_stdout(io.StringIO()):
                return schema.validate(registry.run_reader(self.readers.get(name), path, options))
        return read

    def one_of(self, files, rng):
        """files, {name: bytes}, with one of them damaged (none when rng is None)."""
        name = rng.choice(sorted(files)) if rng else None
        return {n: damaged(data, rng) if n == name else data for n, data in files.items()}

    def cache(self, files, name="level_cached.psarc"):
        """make() for an archive: damage inside one of its files, or to the archive itself."""
        def make(rng):
            whole = rng is not None and rng.random() < 0.2
            path = os.path.join(self.dir, "lv", name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fx.psarc(path, list(self.one_of(files, None if whole else rng).items()))
            if whole:
                with open(path, "rb") as stream:
                    data = stream.read()
                write(path, damaged(data, rng))
            return path
        return make

    def test_hd_level_and_actors(self):
        for game in ("rc1", "dlhd"):
            engine = hd_actors.with_resident(hd.engine_blob(game), [(5, hd_actors.skinned(game == "dlhd")),
                                                                    (6, hd_actors.rigid())])
            files = {"engine.ps3": engine, "vram.ps3": hd.vram_blob()}

            def folder(rng):
                for name, data in self.one_of(files, rng).items():
                    write(os.path.join(self.dir, "level0", name), data)
                return os.path.join(self.dir, "level0", "engine.ps3")
            archive = self.cache({f"ps3data/level0/{name}": data for name, data in files.items()}, "PS3arc.psarc")
            for reader in ("rc.level", "rc.hd_actor"):
                with self.subTest(game=game, reader=reader, source="folder"):
                    self.survive(self.reader(reader, game=game), folder)
                with self.subTest(game=game, reader=reader, source="archive"):
                    self.survive(self.reader(reader, game=game), archive)

    def test_later_levels(self):
        for game, files in (("qfb", {"l/main.dat": later.qfb_main(), "l/vertices.dat": later.qfb_vertices(),
                                     "l/textures.dat": later.textures_dat()}),
                            ("acit", dict(later.a4o_files("acit"))), ("a4o", dict(later.a4o_files("a4o")))):
            with self.subTest(game=game):
                self.survive(self.reader("rc.level", game=game), self.cache(files))

    def test_later_actors(self):
        source = binary.Archive(actors.cache(os.path.join(self.tmp.name, "good.psarc")))
        files = {name: bytes(source.entry(i)) for i, name in enumerate(source.names, 1)}
        self.survive(self.reader("rc.actor", game="a4o", actors="all"), self.cache(files))

    def test_tools_of_destruction(self):
        main = tods.tods_main(extra=tods.level_sections())
        files = {"l/main.dat": main, "l/vertices.dat": tods.level_vertices(), "l/textures.dat": later.textures_dat()}
        with self.subTest("level"):
            self.survive(self.reader("rc.level", game="tods"), self.cache(files))
        with self.subTest("actors"):
            self.survive(self.reader("rc.actor", game="tods", actors="all"),
                         self.cache({**files, "l/main.dat": tods.tods_main(), "l/vertices.dat": tods.tods_vertices()}))
        with self.subTest("collision"):
            self.survive(self.reader("rc.collision", None, game="tods"),
                         self.cache({"l/collision.dat": tods.collision_dat()}))
        level = self.cache(files)(None)
        for option, data in (("debug_dat", tods.level_debug_dat()), ("game_debug_dat", tods.game_debug_dat())):
            path = os.path.join(self.dir, "DEBUG.DAT")
            read = self.reader("rc.level", game="tods", **{option: path})
            with self.subTest(option):
                self.survive(lambda _: read(level), lambda rng: write(path, damaged(data, rng) if rng else data))

    def kz3(self):
        kz3_fixture.write(self.dir)
        files = {}
        for name in os.listdir(self.dir):
            with open(os.path.join(self.dir, name), "rb") as stream:
                files[name] = stream.read()
        return files

    def test_kz3_level(self):
        good = self.kz3()
        rtti = write(os.path.join(self.tmp.name, "rtti.json"), good["rtti.json"])
        path = {name: os.path.join(self.dir, name) for name in good}

        def make(names, opened):
            def damage(rng):
                for name, data in self.one_of({n: good[n] for n in names}, rng).items():
                    write(path[name], data)
                return path[opened]
            return damage
        with self.subTest("files"):
            self.survive(self.reader("kz3.level", "textures", rtti=rtti, shared=path["shared.core"]),
                         make(("level.core", "level.corestream", "shared.core"), "level.core"))
        with self.subTest("archive"):
            self.survive(self.reader("kz3.level", "textures", rtti=rtti, entry="level.core", shared="shared.core"),
                         make(("level.psarc",), "level.psarc"))

    def test_kz3_schema(self):
        level = os.path.join(self.dir, "level.core")
        rtti = json.loads(self.kz3()["rtti.json"])
        path = os.path.join(self.tmp.name, "rtti.json")
        read = self.reader("kz3.level", "textures", rtti=path, shared=os.path.join(self.dir, "shared.core"))
        self.survive(lambda _: read(level),
                     lambda rng: write(path, json.dumps(misshapen(rtti, rng) if rng else rtti).encode()))

    def test_scene(self):
        scene = fixture.scene()
        with self.subTest("values"):
            self.survive(schema.validate, lambda rng: misshapen(scene, rng) if rng else scene)
        path = os.path.join(self.tmp.name, "scene.json")
        data = json.dumps(scene).encode()
        with self.subTest("file"):
            self.survive(lambda p: schema.validate(schema.load(p)),
                         lambda rng: write(path, damaged(data, rng) if rng else data))


if __name__ == "__main__":
    unittest.main()
