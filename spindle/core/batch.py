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
untouched and unverified. A job whose output is
missing after a successful run is an error. Each process gets its own memory, so one large job can't leak into
the next. Plain Python; it only starts Blender.

The conversion cache (cache.py) is on by default, in the user's cache folder, or DIR with --cache: a job whose
inputs, options and tool version are unchanged is not run again, and its outputs come back from the cache.
Outputs the cache put in place are its own: a later run replaces them when their job changed. --rebuild converts
every job again and refreshes its entry; --no-cache runs without the cache, as before. The run ends with a line
of cache statistics.
"""
import argparse
import json
import os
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


def commands(job, blender="blender", record=None):
    """Return the Blender command lines for one job: the build, then the read-back if a .blend is written.
    record: a path where cli.py lists the files the build wrote and the textures it used (for the cache)."""
    output = Path(job["output"]).resolve()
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
        blend = str(Path(job["blend"]).resolve())
        build += ["--blend", blend]
        result.append([blender, *BASE, str(CORE / "readback.py"), "--", blend])
    return result


def _build(job, steps, runner, output, blend):
    print("Building", job.get("reader") or "scene", job["input"], flush=True)
    runner(steps[0], check=True)
    for path in (output, blend):
        if path is not None and not path.is_file():
            raise FileNotFoundError(path)
    for step in steps[1:]:
        runner(step, check=True)


def _written(job, record):
    """[(role, path)] of the files a finished build wrote, from cli.py's record: the output, its sidecar, the
    .blend and, for a reader job, the texture files the reader used (outside the input's folder): "texture" for one
    it created, "shared texture" for one it found already in place with the same bytes and only reused."""
    with open(record, encoding="utf-8") as stream:
        listed = json.load(stream)
    created = {os.path.abspath(p) for p in listed.get("created", [])}
    output = os.path.abspath(job["output"])
    files = [("output", output)]
    sidecar = conversion_cache.sidecar_path(output)
    if os.path.isfile(sidecar):
        files.append(("sidecar", sidecar))
    if job.get("blend"):
        files.append(("blend", os.path.abspath(job["blend"])))
    if job.get("reader"):
        source = os.path.abspath(job["input"])
        source = source if os.path.isdir(source) else os.path.dirname(source)
        for path in listed.get("textures", []):
            path = os.path.abspath(path)
            inside = os.path.commonpath([os.path.realpath(path), os.path.realpath(source)]) == os.path.realpath(source)
            if os.path.isfile(path) and not inside and path not in {p for _, p in files}:
                files.append(("texture" if path in created else "shared texture", path))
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
    cache.clear_job(job)
    record = os.path.join(cache.folder, f".record-{uuid.uuid4().hex}.json")
    try:
        _build(job, commands(job, blender, record), runner, output, blend)
        files = _written(job, record)
    finally:
        if os.path.exists(record):
            os.remove(record)
    for item in cache.store(key, parts, files):
        if item["role"] in conversion_cache.WRITTEN_ROLES:  # a reused texture stays its owner's, or no one's
            cache.record(item["target"], item["sha256"], job)
    cache.save_index()
    return True


def run(jobs, blender="blender", skip_existing=False, runner=subprocess.run, cache=None):
    """Run jobs in order. Returns the number of jobs run (skipped ones, and ones the cache supplied, excluded).
    cache: a cache.Cache, or None to run every job without one."""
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
        _build(job, commands(job, blender), runner, output, blend)
        done += 1
    print("New outputs built and checked", done, flush=True)
    if cache is not None:
        print(cache.stats.line(), flush=True)
    return done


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
