"""Pure-Python tests of the conversion cache (spindle/core/cache.py) through the batch runner, with a stand-in for
Blender that writes outputs derived from its inputs. Synthetic files only; no Blender needed."""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spindle.core import batch, cache, files  # noqa: E402


class FakeBlender:
    """Stands in for Blender: cli.py read/scene writes, with option textures=DIR, one texture per job into DIR the
    way readers do (files.write_once: created, reused when the bytes match, exit 2 when they don't), then OUT (and
    its sidecar with option sidecar=1) and the .blend; then the --record list. An input that says "broken" fails
    after the texture, with a partial record, as cli.py does. readback.py does nothing, or fails with
    fail_readback."""

    def __init__(self, fail_readback=False):
        self.builds, self.fail_readback = [], fail_readback

    def __call__(self, cmd, check=True, **_):
        assert check
        if cmd[6].endswith("readback.py"):
            if self.fail_readback:
                raise subprocess.CalledProcessError(1, cmd)
            return
        args = cmd[cmd.index("--") + 1:]
        positional = 4 if args[0] == "read" else 3
        inp, out = args[positional - 2:positional]
        rest, options, record, blend = args[positional:], {}, None, None
        while rest:
            flag, value, rest = rest[0], rest[1], rest[2:]
            if flag == "--option":
                key, _, val = value.partition("=")
                options[key] = val
            elif flag == "--record":
                record = value
            elif flag == "--blend":
                blend = value
        self.builds.append(Path(inp).name)
        seed = hashlib.sha256(json.dumps([args[0], digest_tree(inp), options], sort_keys=True).encode()).hexdigest()
        textures, created = [], []

        def fail(code):
            if record:
                Path(record).write_text(json.dumps({"complete": False, "created": created}))
            raise subprocess.CalledProcessError(code, cmd)

        if options.get("textures"):
            os.makedirs(options["textures"], exist_ok=True)
            tex = os.path.join(options["textures"], Path(inp).stem + ".dds")
            try:
                if files.write_once(tex, ("texture " + seed).encode()):
                    created.append(tex)
            except files.Conflict:
                fail(2)
            textures.append(tex)
        if "broken" in json.dumps(digest_tree(inp)):
            fail(1)
        Path(out).write_text("glb " + seed)
        if options.get("sidecar") == "1":
            Path(cache.sidecar_path(out)).write_text("colours " + seed)
        if blend:
            Path(blend).write_text("blend " + seed)
        if record:
            Path(record).write_text(json.dumps({"complete": True, "outputs": [out], "textures": textures,
                                                "created": created}))


def digest_tree(path):
    if os.path.isdir(path):
        return sorted((n, Path(path, n).read_text()) for n in os.listdir(path))
    return Path(path).read_text()


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src, self.out, self.store = self.root / "game", self.root / "out", self.root / "cache"
        self.src.mkdir()
        self.out.mkdir()
        for name in ("a", "b", "c"):
            (self.src / f"{name}.lvl").write_text(f"level {name}")
        self.jobs = [{"reader": "demo.level", "input": str(self.src / f"{n}.lvl"), "output": str(self.out / f"{n}.glb"),
                      "blend": str(self.out / f"{n}.blend"),
                      "options": {"textures": str(self.root / "textures"), "sidecar": "1"}} for n in ("a", "b", "c")]
        self.env = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("SPINDLE_")}

    def tearDown(self):
        os.environ.update(self.env)
        self.tmp.cleanup()

    def run_batch(self, jobs=None, tool="tool 1", rebuild=False, skip_existing=False, fake=None):
        """One batch run in a fresh Cache object (as a new process would have). Returns (fake, cache, done)."""
        fake = fake or FakeBlender()
        store = cache.Cache(self.store, tool=tool, rebuild=rebuild)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            done = batch.run(jobs or self.jobs, runner=fake, cache=store, skip_existing=skip_existing)
        self.printed = printed.getvalue()
        return fake, store, done

    def entries(self):
        return sorted(p.parent for p in (self.store / "entries").glob("*/*/entry.json"))

    def test_second_run_converts_nothing(self):
        fake, store, done = self.run_batch()
        self.assertEqual((done, len(fake.builds), store.stats.misses, store.stats.stored), (3, 3, 3, 3))
        before = {p: p.read_bytes() for p in self.out.iterdir()}
        fake, store, done = self.run_batch()
        self.assertEqual((done, fake.builds), (0, []))
        self.assertEqual((store.stats.up_to_date, store.stats.misses), (3, 0))
        self.assertIn("cache: 3 jobs: 3 hits (3 up to date, 0 restored), 0 misses, 0 damaged entries redone, "
                      "0 stored", self.printed)
        self.assertEqual({p: p.read_bytes() for p in self.out.iterdir()}, before)

    def test_changed_input_reconverts_only_it(self):
        self.run_batch()
        old = (self.out / "b.glb").read_text()
        (self.src / "b.lvl").write_text("level b, edited")
        fake, store, done = self.run_batch()
        self.assertEqual(fake.builds, ["b.lvl"])
        self.assertEqual((store.stats.up_to_date, store.stats.misses), (2, 1))
        self.assertNotEqual((self.out / "b.glb").read_text(), old)
        # The edit undone: the first entry is still there, so b comes back from the cache.
        (self.src / "b.lvl").write_text("level b")
        fake, store, _ = self.run_batch()
        self.assertEqual((fake.builds, store.stats.restored), ([], 1))
        self.assertEqual((self.out / "b.glb").read_text(), old)

    def test_companion_option_file_and_environment(self):
        self.run_batch()
        (self.src / "ab.stream").write_text("not a companion: another stem")
        self.assertEqual(self.run_batch()[0].builds, [])
        (self.src / "a.lvlstream").write_text("streamed data, as LEVEL.corestream beside LEVEL.core")
        self.assertEqual(self.run_batch()[0].builds, ["a.lvl"])
        schema = self.root / "schema.json"
        schema.write_text("{}")
        jobs = [dict(j, options=dict(j["options"], schema=str(schema))) for j in self.jobs]
        self.assertEqual(len(self.run_batch(jobs)[0].builds), 3)
        self.assertEqual(self.run_batch(jobs)[0].builds, [])
        schema.write_text('{"changed": 1}')
        self.assertEqual(len(self.run_batch(jobs)[0].builds), 3)
        os.environ["SPINDLE_DEMO_SETTING"] = "1"
        try:
            self.assertEqual(len(self.run_batch(jobs)[0].builds), 3)
            self.assertEqual(self.run_batch(jobs)[0].builds, [])
        finally:
            del os.environ["SPINDLE_DEMO_SETTING"]

    def test_changed_option_or_tool_version_invalidates(self):
        self.run_batch()
        jobs = [dict(j) for j in self.jobs]
        jobs[2]["options"] = dict(jobs[2]["options"], lod="1")
        self.assertEqual(self.run_batch(jobs)[0].builds, ["c.lvl"])
        fake, store, _ = self.run_batch(jobs, tool="tool 2")
        self.assertEqual(len(fake.builds), 3)
        self.assertEqual(self.run_batch(jobs, tool="tool 2")[0].builds, [])

    def test_damaged_entries_are_detected_and_redone(self):
        self.run_batch()
        entries = self.entries()
        self.assertEqual(len(entries), 3)
        stored = entries[0] / "0"
        stored.write_bytes(stored.read_bytes() + b"!")
        (entries[1] / "entry.json").write_text("{not json")
        (self.out / "a.glb").unlink()
        (self.out / "b.glb").unlink()
        (self.out / "c.glb").unlink()
        fake, store, done = self.run_batch()
        self.assertEqual((store.stats.corrupt, done, store.stats.restored), (2, 2, 1))
        self.assertEqual(len(self.entries()), 3)
        self.assertIn("damaged entry", self.printed)
        self.assertEqual(self.run_batch()[0].builds, [])

    def test_missing_outputs_and_textures_are_restored(self):
        self.run_batch()
        want = {p: p.read_bytes() for p in list(self.out.iterdir()) + list((self.root / "textures").iterdir())}
        self.assertEqual(len(want), 12)  # per job: .glb, sidecar, .blend and a texture
        for path in want:
            path.unlink()
        fake, store, _ = self.run_batch()
        self.assertEqual((fake.builds, store.stats.restored), ([], 3))
        self.assertEqual({p: p.read_bytes() for p in want}, want)

    def test_files_the_cache_did_not_write_are_left_alone(self):
        foreign = self.out / "a.glb"
        foreign.write_text("made by hand")
        with self.assertRaises(cache.CacheError):
            self.run_batch()
        self.assertEqual(foreign.read_text(), "made by hand")
        fake, store, done = self.run_batch(skip_existing=True)
        self.assertEqual((fake.builds, foreign.read_text()), (["b.lvl", "c.lvl"], "made by hand"))
        foreign.unlink()
        # An output the cache wrote but someone edited since is not replaced either.
        edited = self.out / "b.glb"
        edited.write_text("touched up")
        (self.src / "b.lvl").write_text("level b, edited")
        with self.assertRaises(cache.CacheError):
            self.run_batch(skip_existing=False)
        self.assertEqual(edited.read_text(), "touched up")

    def test_hand_copied_output_stays_unowned(self):
        """A cache hit whose output is already in place, as a copy made by hand, must not take that copy over: a
        later change of the input leaves it alone (an error, or a skip with --skip-existing)."""
        job = {"reader": "demo.level", "input": str(self.src / "a.lvl"), "output": str(self.out / "asset.glb"),
               "options": {"sidecar": "1"}}
        self.run_batch([job])
        elsewhere = self.root / "copy"
        elsewhere.mkdir()
        copy = elsewhere / "asset.glb"
        copy.write_bytes((self.out / "asset.glb").read_bytes())
        other = dict(job, output=str(copy))
        fake, store, _ = self.run_batch([other])
        self.assertEqual((fake.builds, store.stats.restored), ([], 1))  # the missing sidecar came from the cache
        self.assertFalse(store.owned(str(copy)))
        self.assertTrue(store.owned(cache.sidecar_path(str(copy))))
        self.run_batch([other])  # up to date: still not the cache's
        mine = copy.read_bytes()
        (self.src / "a.lvl").write_text("level a, edited")
        with self.assertRaises(cache.CacheError):
            self.run_batch([other])
        fake, _, done = self.run_batch([other], skip_existing=True)
        self.assertEqual((fake.builds, done, copy.read_bytes()), ([], 0, mine))

    def test_reused_texture_keeps_its_owner(self):
        """Two jobs reading one input into one texture folder: the first writes the texture, the second only reuses
        it. The entry tells them apart, and the reused file stays the first job's."""
        tex_dir = self.root / "textures"
        first = {"reader": "demo.level", "input": str(self.src / "a.lvl"), "output": str(self.out / "a.glb"),
                 "options": {"textures": str(tex_dir)}}
        second = dict(first, output=str(self.out / "a-again.glb"))
        fake, store, done = self.run_batch([first, second])
        self.assertEqual(done, 2)
        texture = str(tex_dir / "a.dds")
        self.assertEqual(store.index[texture]["job"], str(self.out / "a.glb"))
        roles = {}
        for entry in self.entries():
            data = json.loads((entry / "entry.json").read_text())
            roles[Path(data["made from"]["output name"]).stem] = sorted(f["role"] for f in data["files"])
        self.assertEqual(roles, {"a": ["output", "texture"], "a-again": ["output", "shared texture"]})

    def test_no_cache_refuses_an_existing_sidecar(self):
        planted = Path(cache.sidecar_path(str(self.out / "a.glb")))
        planted.write_bytes(b"colours the player keeps")
        with self.assertRaises(FileExistsError), contextlib.redirect_stdout(io.StringIO()):
            batch.run(self.jobs, runner=FakeBlender())
        self.assertEqual(planted.read_bytes(), b"colours the player keeps")
        self.assertFalse((self.out / "a.glb").exists())

    def everything(self):
        """{path: bytes} of every file in the output and texture folders (staging folders and set-aside files
        included, so leftovers show)."""
        out = {}
        for folder in (self.out, self.root / "textures"):
            for path in sorted(folder.rglob("*")) if folder.is_dir() else []:
                if path.is_file():
                    out[path] = path.read_bytes()
        return out

    def test_failed_rebuild_keeps_the_last_good_set(self):
        """A conversion that fails (bad input) or whose read-back fails leaves every earlier output, the .glb, its
        sidecar, the .blend and the texture, byte for byte, with nothing of the failed build left behind."""
        self.run_batch()
        before = self.everything()
        self.assertEqual(len(before), 12)
        (self.src / "b.lvl").write_text("level b, broken")
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_batch()
        self.assertEqual(self.everything(), before)
        (self.src / "b.lvl").write_text("level b, edited")
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_batch(fake=FakeBlender(fail_readback=True))
        self.assertEqual(self.everything(), before)
        # Must fail: the same change with a passing read-back does replace b's set, and only b's.
        fake, store, done = self.run_batch()
        self.assertEqual((fake.builds, done), (["b.lvl"], 1))
        after = self.everything()
        self.assertEqual(set(after), set(before))
        changed = sorted(p.name for p in after if after[p] != before[p])
        self.assertEqual(changed, ["b.blend", "b.dds", "b.glb", "b.instance-colors.bin"])
        # The input put back: the first entry still exists, and the cache's own files are replaced from it.
        (self.src / "b.lvl").write_text("level b")
        fake, store, _ = self.run_batch()
        self.assertEqual((fake.builds, store.stats.restored), ([], 1))
        self.assertEqual(self.everything(), before)

    def test_failed_build_without_the_cache_publishes_nothing(self):
        with self.assertRaises(subprocess.CalledProcessError), contextlib.redirect_stdout(io.StringIO()):
            batch.run(self.jobs[:1], runner=FakeBlender(fail_readback=True))
        self.assertEqual(self.everything(), {})  # no .glb, no staging folder, and the new texture removed
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(batch.run(self.jobs[:1], runner=FakeBlender()), 1)
        self.assertEqual(sorted(p.name for p in self.everything()),
                         ["a.blend", "a.dds", "a.glb", "a.instance-colors.bin"])

    def test_reconversion_replaces_its_own_textures(self):
        self.run_batch()
        texture = self.root / "textures" / "a.dds"
        old = texture.read_text()
        (self.src / "a.lvl").write_text("level a, edited")
        self.assertEqual(self.run_batch()[0].builds, ["a.lvl"])
        self.assertNotEqual(texture.read_text(), old)

    def test_rebuild_and_no_cache(self):
        self.run_batch()
        fake, store, done = self.run_batch(rebuild=True)
        self.assertEqual((len(fake.builds), store.stats.stored), (3, 3))
        self.assertEqual(len(self.entries()), 3)
        with self.assertRaises(FileExistsError), contextlib.redirect_stdout(io.StringIO()):
            batch.run(self.jobs, runner=FakeBlender())

    def test_scene_jobs_hash_their_textures(self):
        scene = self.src / "scene.json"
        (self.src / "checker.png").write_text("pixels")
        scene.write_text(json.dumps({"schema": "spindle/scene", "version": 1,
                                     "textures": [{"name": "checker", "path": "checker.png"}]}))
        jobs = [{"reader": None, "input": str(scene), "output": str(self.out / "scene.glb")}]
        self.assertEqual(self.run_batch(jobs)[0].builds, ["scene.json"])
        self.assertEqual(self.run_batch(jobs)[0].builds, [])
        (self.src / "checker.png").write_text("other pixels")
        self.assertEqual(self.run_batch(jobs)[0].builds, ["scene.json"])
        # A scene build's textures are inputs: never copied into the cache.
        entry = json.loads((self.entries()[0] / "entry.json").read_text())
        self.assertNotIn("texture", {f["role"] for f in entry["files"]})

    def test_folder_input(self):
        level = self.src / "level01"
        level.mkdir()
        (level / "geometry.dat").write_text("mesh")
        jobs = [{"reader": "demo.level", "input": str(level), "output": str(self.out / "level01.glb")}]
        self.assertEqual(self.run_batch(jobs)[0].builds, ["level01"])
        self.assertEqual(self.run_batch(jobs)[0].builds, [])
        (level / "textures.dat").write_text("new file in the folder")
        self.assertEqual(self.run_batch(jobs)[0].builds, ["level01"])

    def test_tool_version_parts(self):
        root = self.root / "spindle"
        for rel in ("core/a.py", "formats/__init__.py", "formats/one/r.py", "formats/two/r.py"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(rel)
        (root / "blender_manifest.toml").write_text('id = "spindle"\nversion = "9.8.7"\n')
        self.assertEqual(cache.spindle_version(str(root)), "9.8.7")
        one, two, core = (cache.source_hash(t, str(root)) for t in ("one", "two", None))
        (root / "formats/two/r.py").write_text("changed")
        self.assertEqual(cache.source_hash("one", str(root)), one)
        self.assertNotEqual(cache.source_hash("two", str(root)), two)
        (root / "core/a.py").write_text("changed")
        self.assertNotEqual(cache.source_hash(None, str(root)), core)
        self.assertNotEqual(cache.source_hash("one", str(root)), one)

    def test_blender_identity_and_cli_flags(self):
        class Done:
            stdout = "Blender 5.2.2 LTS\n\tbuild date: x\n\tbuild hash: abc123\n"
        seen = []
        self.assertEqual(cache.blender_identity("blender", lambda cmd, **kw: seen.append(cmd) or Done()),
                         "Blender 5.2.2 LTS | build hash: abc123")
        self.assertEqual(seen[0][-1], "--version")
        jobs = self.root / "jobs.json"
        jobs.write_text(json.dumps(self.jobs))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            batch.main([str(jobs), "--no-cache", "--rebuild"])
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            batch.main([str(jobs), "--no-cache", "--cache", str(self.store)])

    def test_record_flag_in_commands(self):
        steps = batch.commands(self.jobs[0], record="/r.json")
        self.assertEqual(steps[0][-4:], ["--record", "/r.json", "--blend", str(Path(self.jobs[0]["blend"]).resolve())])
        self.assertNotIn("--record", batch.commands(self.jobs[0])[0])


if __name__ == "__main__":
    unittest.main()
