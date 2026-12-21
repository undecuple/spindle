"""Run many reads or scene builds, one fresh Blender process each (the batch runner adapted from rc-blender).

    python3 spindle/core/batch.py JOBS.json [--blender PATH] [--skip-existing]
                                            [--cache DIR | --no-cache] [--rebuild]

JOBS.json is a list of jobs:

    [{"reader": "demo.level", "input": "/path/to/your/file", "output": "out/level.glb",
      "blend": "out/level.blend", "options": {"key": "value"}},
     {"reader": null, "input": "scene.json", "output": "out/scene.glb"}]

A job with a reader runs cli.py's read command; a job without one builds a neutral scene file (cli.py scene).
When "blend" is given, the saved .blend is then checked by readback.py in a second fresh process. An existing
output (the .glb, its instance-colour sidecar or the .blend) is an error unless --skip-existing, which leaves it
untouched and unverified. A job whose output is missing after a successful run is an error.

Every job is built into a staging folder beside each destination and checked there; only then is the new set
moved into place. A failed job leaves the earlier outputs as they were (see _Conversion). Each process gets its own
memory, so one large job can't leak into the next. Plain Python; it only starts Blender.

The conversion cache (cache.py) is on by default, in the user's cache folder, or DIR with --cache: a job whose
inputs, options and tool version are unchanged is not run again, and its outputs come back from the cache.
Outputs the cache put in place are its own: a later run replaces them when their job changed and the new set
passed. --rebuild converts every job again and refreshes its entry; --no-cache runs without the cache, as before.
The run ends with a line of cache statistics.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

CORE = Path(__file__).resolve().parent
BASE = ["-b", "--factory-startup", "--python-exit-code", "1", "-P"]
try:
    from . import cache as conversion_cache
except ImportError:  # run as a script
    sys.path.insert(0, str(CORE))
    import cache as conversion_cache  # noqa: E402


STAGING = ".spindle-staging-"  # a job's build goes to a folder named this beside each destination
ASIDE = ".spindle-old-"         # an earlier conversion's texture, set aside while the job is converted again


def commands(job, blender="blender", record=None, output=None, blend=None):
    """Return the Blender command lines for one job: the build, then the read-back if a .blend is written.
    record: a path where cli.py lists the files the build wrote and the textures it used (for the cache).
    output, blend: where the build writes, in place of the job's own paths (the batch runner's staging folder)."""
    output = Path(output or job["output"]).resolve()
    if job.get("reader"):
        build = [blender, *BASE, str(CORE / "cli.py"), "--", "read", job["reader"],
                 str(Path(job["input"]).resolve()), str(output)]
        for key, value in sorted(job.get("options", {}).items()):
            build += ["--option", f"{key}={value}"]
    else:
        build = [blender, *BASE, str(CORE / "cli.py"), "--", "scene", str(Path(job["input"]).resolve()), str(output)]
    if record:
        build += ["--record", str(record)]
    result = [build]
    if job.get("blend"):
        blend = str(Path(blend or job["blend"]).resolve())
        build += ["--blend", blend]
        result.append([blender, *BASE, str(CORE / "readback.py"), "--", blend])
    return result


def _build(job, steps, runner, output, blend):
    print("Building", job.get("reader") or "scene", job["input"], flush=True)
    runner(steps[0], check=True)
    for path in (output, blend):
        if path is not None and not path.is_file():
            raise FileNotFoundError(path)
    sidecar = _sidecar_named(output)
    if sidecar and not (output.parent / sidecar).is_file():
        raise FileNotFoundError(output.parent / sidecar)
    for step in steps[1:]:
        runner(step, check=True)


def _sidecar_named(path):
    """The instance-colour sidecar file a .glb or .gltf names in its nodes' extras, or None."""
    try:
        with open(path, "rb") as stream:
            data = stream.read()
        if data[:4] == b"glTF":
            size = int.from_bytes(data[12:16], "little")
            data = data[20:20 + size]
        doc = json.loads(data.decode("utf-8"))
    except (OSError, ValueError):
        return None
    for node in doc.get("nodes", []) if isinstance(doc, dict) else []:
        ref = (node.get("extras") or {}).get("spindle_instance_colors") if isinstance(node, dict) else None
        if isinstance(ref, dict) and isinstance(ref.get("file"), str):
            return os.path.basename(ref["file"])
    return None


def _written(job, listed, staged):
    """[(role, path, source)] of the files a finished build wrote, from cli.py's record: the output, its sidecar,
    the .blend and, for a reader job, the texture files the reader used (outside the input's folder): "texture" for
    one it created, "shared texture" for one it found already in place with the same bytes and only reused. path is
    where the file belongs; source is where it is now (the staging folder, or path itself for a texture)."""
    created = {os.path.abspath(p) for p in listed.get("created", [])}
    output = os.path.abspath(job["output"])
    files = [("output", output, str(staged["output"]))]
    sidecar = conversion_cache.sidecar_path(str(staged["output"]))
    if os.path.isfile(sidecar):
        files.append(("sidecar", conversion_cache.sidecar_path(output), sidecar))
    if job.get("blend"):
        files.append(("blend", os.path.abspath(job["blend"]), str(staged["blend"])))
    if job.get("reader"):
        source = os.path.abspath(job["input"])
        source = source if os.path.isdir(source) else os.path.dirname(source)
        for path in listed.get("textures", []):
            path = os.path.abspath(path)
            inside = os.path.commonpath([os.path.realpath(path), os.path.realpath(source)]) == os.path.realpath(source)
            if os.path.isfile(path) and not inside and path not in {p for _, p, _ in files}:
                files.append(("texture" if path in created else "shared texture", path, path))
    return files


class _Conversion:
    """One job converted without touching its last good outputs until the new set is complete.

    The build writes the .glb (and its sidecar) and the .blend into a staging folder beside each destination; the
    read-back checks the staged .blend. aside lists texture files of the job's earlier conversion (the cache's own),
    which are renamed out of the way first so the reader can write them again. Only when the build and read-back
    succeed is the new set published (each staged file renamed onto its destination, a stale sidecar removed) and
    the set-aside textures dropped. On any failure the staging folders and the textures the failed build created are
    removed and the set-aside textures come back, so the earlier outputs stay exactly as they were."""

    def __init__(self, job, blender, runner, output, blend):
        self.job, self.blender, self.runner, self.output, self.blend = job, blender, runner, output, blend
        self.token = uuid.uuid4().hex[:12]
        self.folders, self.aside, self.listed = [], [], {}
        self.staged = {"output": self._stage(output), "blend": self._stage(blend) if blend else None}
        self.record = self.folders[0] / ".spindle-record.json"

    def set_aside(self, paths):
        for path in paths:
            moved = os.path.join(os.path.dirname(path), f"{ASIDE}{self.token}-{os.path.basename(path)}")
            os.replace(path, moved)
            self.aside.append((path, moved))

    def _stage(self, path):
        folder = path.parent / f"{STAGING}{self.token}"
        if folder not in self.folders:
            folder.mkdir(parents=True)
            self.folders.append(folder)
        return folder / path.name

    def build(self):
        """Build and check into staging. Returns [(role, path, source)] (see _written)."""
        steps = commands(self.job, self.blender, self.record, self.staged["output"], self.staged["blend"])
        try:
            _build(self.job, steps, self.runner, self.staged["output"], self.staged["blend"])
        finally:
            self.listed = self._read_record()
        return _written(self.job, self.listed, self.staged)

    def _read_record(self):
        try:
            with open(self.record, encoding="utf-8") as stream:
                listed = json.load(stream)
            return listed if isinstance(listed, dict) else {}
        except (OSError, ValueError):
            return {}

    def publish(self, files, replaceable):
        """Move the staged files onto their destinations; replaceable(path) raises for a destination that may not
        be replaced (checked again here, just before)."""
        moves = [(source, path) for role, path, source in files if source != path]
        stale = conversion_cache.sidecar_path(str(self.output))
        for _, path in moves:
            replaceable(path)
        if stale not in {path for _, path in moves} and os.path.exists(stale):
            replaceable(stale)
            os.remove(stale)
        for source, path in moves:
            os.replace(source, path)
        for _, moved in self.aside:
            os.remove(moved)
        self.aside = []

    def roll_back(self):
        for path in self.listed.get("created", []) if isinstance(self.listed.get("created"), list) else []:
            path = os.path.abspath(path)
            if os.path.isfile(path) and path not in {p for p, _ in self.aside}:
                os.remove(path)  # made by the failed build, by write_once: never someone else's file
        for path, moved in self.aside:
            os.replace(moved, path)
        self.aside = []

    def close(self):
        for folder in self.folders:
            if folder.name == f"{STAGING}{self.token}" and folder.is_dir():
                shutil.rmtree(folder)


def _convert(job, blender, runner, output, blend, replaceable, aside=(), keep=None):
    """Convert one job through staging (see _Conversion) and publish it. keep(files) runs after the build checked
    out and before anything is published (the cache stores its entry there); a failure there rolls back too.
    Returns the published [(role, path, source)]."""
    conversion = _Conversion(job, blender, runner, output, blend)
    try:
        try:
            conversion.set_aside(aside)
            files = conversion.build()
            if keep:
                keep(files)
            conversion.publish(files, replaceable)
        except BaseException:
            conversion.roll_back()
            raise
    finally:
        conversion.close()
    return files


def _run_cached(job, cache, blender, skip_existing, runner, output, blend):
    """One job through the cache. Returns True when it was converted, False when the cache supplied it or it was
    skipped."""
    key, parts = cache.key(job)
    cache.stats.jobs += 1
    files = None if cache.rebuild else cache.lookup(key)
    try:
        if files is not None:
            copied = cache.restore(key, files, job)
            if copied:
                cache.stats.restored += 1
                print("Restored from the cache", output, f"({copied} files)", flush=True)
            else:
                cache.stats.up_to_date += 1
                print("Up to date", output, flush=True)
            return False
        for path in (output, blend, Path(conversion_cache.sidecar_path(str(output)))):
            if path is not None:
                cache.check_replaceable(str(path))
    except conversion_cache.CacheError:
        if not skip_existing:
            raise
        print("SKIPPED without verification", output, flush=True)
        return False
    finally:
        cache.save_index()
    cache.stats.misses += 1
    earlier = cache.job_files(job)
    destinations = {str(output), str(blend), conversion_cache.sidecar_path(str(output))}
    aside = [path for path in earlier if path not in destinations]
    stored = []
    files = _convert(job, blender, runner, output, blend, cache.check_replaceable, aside,
                     keep=lambda files: stored.extend(cache.store(key, parts, files)))
    cache.forget_job(job)
    for item in stored:
        if item["role"] in conversion_cache.WRITTEN_ROLES:  # a reused texture stays its owner's, or no one's
            cache.record(item["target"], item["sha256"], job)
    cache.save_index()
    return True


def run(jobs, blender="blender", skip_existing=False, runner=subprocess.run, cache=None):
    """Run jobs in order. Returns the number of jobs run (skipped ones, and ones the cache supplied, excluded).
    cache: a cache.Cache, or None to run every job without one. Each job is built into a staging folder beside its
    outputs and published only once its build and read-back succeed (see _Conversion)."""
    outputs = [Path(j["output"]).resolve() for j in jobs]
    if len(set(outputs)) != len(outputs):
        raise ValueError("two jobs write the same output")
    done = 0
    for job, output in zip(jobs, outputs):
        blend = Path(job["blend"]).resolve() if job.get("blend") else None
        if cache is not None:
            done += _run_cached(job, cache, blender, skip_existing, runner, output, blend)
            continue
        sidecar = Path(conversion_cache.sidecar_path(str(output)))
        existing = [p for p in (output, blend, sidecar) if p is not None and p.exists()]
        if existing:
            if not skip_existing:
                raise FileExistsError(existing[0])
            print("SKIPPED without verification", output, flush=True)
            continue
        _convert(job, blender, runner, output, blend, _absent)
        done += 1
    print("New outputs built and checked", done, flush=True)
    if cache is not None:
        print(cache.stats.line(), flush=True)
    return done


def _absent(path):
    if os.path.lexists(path):
        raise FileExistsError(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("jobs", type=Path)
    parser.add_argument("--blender", default="blender")
    parser.add_argument("--skip-existing", action="store_true",
                        help="leave existing outputs untouched and unverified")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--cache", metavar="DIR", help="the conversion cache folder (default: the user's cache "
                       "folder, spindle/conversions)")
    where.add_argument("--no-cache", action="store_true", help="run every job without the conversion cache")
    parser.add_argument("--rebuild", action="store_true", help="convert every job again and refresh the cache")
    args = parser.parse_args(argv)
    jobs = json.loads(args.jobs.read_text(encoding="utf-8"))
    if not isinstance(jobs, list) or not jobs or not all(
            isinstance(j, dict) and j.get("input") and j.get("output") for j in jobs):
        parser.error("JOBS must be a non-empty list of objects with input and output")
    if args.rebuild and args.no_cache:
        parser.error("--rebuild refreshes the cache; it has no meaning with --no-cache")
    try:
        cache = None
        if not args.no_cache:
            cache = conversion_cache.Cache(args.cache or conversion_cache.default_folder(), blender=args.blender,
                                           runner=subprocess.run, rebuild=args.rebuild)
        run(jobs, args.blender, args.skip_existing, cache=cache)
    except (FileExistsError, FileNotFoundError, ValueError, OSError, subprocess.CalledProcessError,
            conversion_cache.CacheError) as error:
        print(f"batch: {error}", file=sys.stderr)
        if cache is not None:
            print(cache.stats.line(), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
