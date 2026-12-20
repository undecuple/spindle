"""Run many reads or scene builds, one fresh Blender process each (the batch runner adapted from rc-blender).

    python3 spindle/core/batch.py JOBS.json [--blender PATH] [--skip-existing]

JOBS.json is a list of jobs:

    [{"reader": "demo.level", "input": "/path/to/your/file", "output": "out/level.glb",
      "blend": "out/level.blend", "options": {"key": "value"}},
     {"reader": null, "input": "scene.json", "output": "out/scene.glb"}]

A job with a reader runs cli.py's read command; a job without one builds a neutral scene file (cli.py scene).
When "blend" is given, the saved .blend is then checked by readback.py in a second fresh process. An existing
output is an error unless --skip-existing, which leaves it untouched and unverified. A job whose output is
missing after a successful run is an error. Each process gets its own memory, so one large job can't leak into
the next. Plain Python; it only starts Blender.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parent
BASE = ["-b", "--factory-startup", "--python-exit-code", "1", "-P"]


def commands(job, blender="blender"):
    """Return the Blender command lines for one job: the build, then the read-back if a .blend is written."""
    output = Path(job["output"]).resolve()
    if job.get("reader"):
        build = [blender, *BASE, str(CORE / "cli.py"), "--", "read", job["reader"],
                 str(Path(job["input"]).resolve()), str(output)]
        for key, value in sorted(job.get("options", {}).items()):
            build += ["--option", f"{key}={value}"]
    else:
        build = [blender, *BASE, str(CORE / "cli.py"), "--", "scene", str(Path(job["input"]).resolve()), str(output)]
    result = [build]
    if job.get("blend"):
        blend = str(Path(job["blend"]).resolve())
        build += ["--blend", blend]
        result.append([blender, *BASE, str(CORE / "readback.py"), "--", blend])
    return result


def run(jobs, blender="blender", skip_existing=False, runner=subprocess.run):
    """Run jobs in order. Returns the number of jobs run (skipped ones excluded)."""
    outputs = [Path(j["output"]).resolve() for j in jobs]
    if len(set(outputs)) != len(outputs):
        raise ValueError("two jobs write the same output")
    done = 0
    for job, output in zip(jobs, outputs):
        blend = Path(job["blend"]).resolve() if job.get("blend") else None
        existing = [p for p in (output, blend) if p is not None and p.exists()]
        if existing:
            if not skip_existing:
                raise FileExistsError(existing[0])
            print("SKIPPED without verification", output, flush=True)
            continue
        steps = commands(job, blender)
        print("Building", job.get("reader") or "scene", job["input"], flush=True)
        runner(steps[0], check=True)
        for path in (output, blend):
            if path is not None and not path.is_file():
                raise FileNotFoundError(path)
        for step in steps[1:]:
            runner(step, check=True)
        done += 1
    print("New outputs built and checked", done, flush=True)
    return done


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("jobs", type=Path)
    parser.add_argument("--blender", default="blender")
    parser.add_argument("--skip-existing", action="store_true",
                        help="leave existing outputs untouched and unverified")
    args = parser.parse_args(argv)
    jobs = json.loads(args.jobs.read_text(encoding="utf-8"))
    if not isinstance(jobs, list) or not jobs or not all(
            isinstance(j, dict) and j.get("input") and j.get("output") for j in jobs):
        parser.error("JOBS must be a non-empty list of objects with input and output")
    try:
        run(jobs, args.blender, args.skip_existing)
    except (FileExistsError, FileNotFoundError, ValueError, subprocess.CalledProcessError) as error:
        print(f"batch: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
