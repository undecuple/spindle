"""Godot import test: what Godot 4.7 makes of Spindle's glTF, beyond what the glTF validator can see.

    python3 tests/godot_import.py OUT_FOLDER     # Blender on PATH; Godot from $SPINDLE_GODOT or godot on PATH

Exports synthetic scenes through the headless CLI (the core fixture, clips at 15, 30 and 60 fps, a Killzone 3 level
and an R&C HD level), imports them into a throwaway Godot project with `godot --headless --import`, then loads and
instantiates each one in Godot (tests/godot_check.gd) and checks:
- resource sharing: objects that share a mesh in the scene share one Mesh resource in Godot;
- metadata: each object's custom properties arrive as the node's glTF extras;
- skin bindings: the skinned mesh has a Skin with a bind per bone and a Skeleton3D holding the rig's bones;
- animation times: every clip's length is its last source key in seconds, whatever its frame rate;
- the per-instance colour sidecar a node's extras name sits beside the GLB;
- tests/skin_check.py's two-joint skin, exported and imported too: the Skin's binds against the Skeleton3D's bones,
  parents and rests, the mesh's bone indices and 16-bit weights, each bone's global rest times its bind pose against
  the identity, and the vertex positions at the clip's bind, midpoint and endpoint keys against skin_check's scalar
  reference. The poses are read from the exported GLB's keys (OUT/project/skin.poses.json) and set straight on the
  skeleton, never through Godot's baked clip (see tests/skin_check.py).
A structurally valid GLB can still carry a wrong duration or a dangling sidecar; this is where they show. Clip
lengths only: whether Godot's import keeps every intermediate key of a fast clip is a check of the port's import
settings, not of Spindle's export.

Blender and Godot run with a private home under OUT/src/home: HOME, the XDG config, data, cache and state folders
and PYTHONUSERBASE (on Windows also USERPROFILE, APPDATA and LOCALAPPDATA), without any BLENDER_USER_* variable, so
neither reads nor writes the user's own settings. Their logs are in OUT/src/logs (core, timing, kz3, rc1,
godot-import and godot-check .log), inside a folder this run made, each opened with O_NOFOLLOW.

OUT may be reused. The step records what it made there in a mark, OUT/.spindle-godot-import (JSON: for the src and
project folders it made, each one's device, inode and a random nonce that the folder's owner file, .spindle-owner,
holds), and at the next run deletes only those two folders, and only when each is still the very folder the mark
names: opened with O_DIRECTORY|O_NOFOLLOW, the open folder's device and inode are the recorded ones, and its owner
file, opened from the folder's descriptor with O_NOFOLLOW, is a regular file of yours holding the recorded nonce (an
inode the file system reused for another folder can't pass). So nothing from an earlier run can satisfy a check. OUT
is opened once (O_DIRECTORY|O_NOFOLLOW) and every name in it is checked, read, made and deleted through that
descriptor where the system allows (Linux and macOS; deleting so needs Python 3.11, before that, and on Windows, by
path). It never follows a link and refuses (exit 2, deleting nothing) an OUT whose path holds a link, a mark that is
a link, not a regular file, not yours, not a mark or swapped while it was read, a src or project the mark and owner
file don't match, and anything it can't check. The mark is created with O_EXCL|O_NOFOLLOW and never written in
place: a new record goes to a new file beside it under a random name, which then replaces it. Signals are held
while it does this. If something fails after it cleared its folders, the message names what was cleared and says
to delete what is left by hand.

Each Blender or Godot run is stopped after $SPINDLE_GODOT_IMPORT_TIMEOUT seconds (default 600; terminate, 10 s, then
kill), with the end of its log. On SIGTERM, SIGINT, SIGHUP or SIGQUIT (SIGBREAK where there is one) the running
child is stopped too and the step exits 128 + the signal. Signals are held (a flag) while a child runs: the step
polls the child and acts on a signal itself, stopping the child first, so a signal never cuts a stop short and never
interrupts subprocess's own wait. SIGCHLD is set to its default (an ignored one, inherited from the caller,
would hide the children's exit codes). On Linux each child also gets SIGKILL from the kernel if the step dies first
(PR_SET_PDEATHSIG); if prctl fails, the child's log says so and it runs without that guard.

Prints every failed check and exits 1 if there was one (or a tool failed or timed out), 2 when OUT can't be used.
Uses only synthetic files the test writes.
"""
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]

import fixture  # noqa: E402
import glb  # noqa: E402
import kz3_fixture  # noqa: E402
import skin_check  # noqa: E402
import test_rc_hd_level  # noqa: E402

# The folders the step makes in OUT, the only ones it ever deletes; the mark that records them; and the owner file
# each holds, whose random nonce the mark records too.
OWNED = ("src", "project")
MARK = ".spindle-godot-import"
MARK_TOOL = "spindle-godot-import"
OWNER = ".spindle-owner"
TIMEOUT = float(os.environ.get("SPINDLE_GODOT_IMPORT_TIMEOUT") or 600)
GRACE = 10  # seconds between asking a child to end and killing it
BLENDER_USER_VARS = ("BLENDER_USER_CONFIG", "BLENDER_USER_SCRIPTS", "BLENDER_USER_RESOURCES",
                     "BLENDER_USER_EXTENSIONS", "BLENDER_USER_DATAFILES")
NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
DIRECTORY = getattr(os, "O_DIRECTORY", 0)
NONBLOCK = getattr(os, "O_NONBLOCK", 0)
# OUT is opened once and every name in it looked up through that descriptor where the system allows (Linux, macOS);
# elsewhere (Windows) by path. Deleting through the descriptor needs Python 3.11's shutil.rmtree(dir_fd=...).
USE_DIR_FD = bool(DIRECTORY) and {os.open, os.stat, os.mkdir, os.rename} <= os.supports_dir_fd
RMTREE_DIR_FD = USE_DIR_FD and sys.version_info >= (3, 11) and shutil.rmtree.avoids_symlink_attacks


class held:
    """Stop signals: one exits the step at once (SystemExit 128 + the signal), except while a child runs or OUT is
    being claimed; then it is held (a flag, not a blocked signal mask, which the child would inherit) and acted on
    when that is done (run() checks it while it waits). Use `with held():`."""
    pending = None
    exiting = False
    depth = 0

    def __enter__(self):
        held.depth += 1

    def __exit__(self, *exc):
        held.depth -= 1
        if held.depth == 0 and held.pending is not None and not held.exiting and exc[0] is None:
            exit_on(held.pending)
        return False


def exit_on(signum):
    held.exiting = True
    print(f"godot import: stopped by {signal.Signals(signum).name}", file=sys.stderr, flush=True)
    raise SystemExit(128 + signum)


def on_signal(signum, frame):
    if held.pending is None:
        held.pending = signum
    if held.depth == 0 and not held.exiting:
        exit_on(held.pending)


for _name in ("SIGTERM", "SIGINT", "SIGHUP", "SIGQUIT", "SIGBREAK"):
    if hasattr(signal, _name):
        signal.signal(getattr(signal, _name), on_signal)
if hasattr(signal, "SIGCHLD"):  # an ignored SIGCHLD, inherited from the caller, would hide the children's exit codes
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)


def refuse(text, cleared=()):
    if cleared:
        print(f"godot import: {text}. This run had already cleared {', '.join(cleared)} in {out}: delete what is "
              f"left of them and any {MARK}.*.new there by hand, or give a new folder", file=sys.stderr)
    else:
        print(f"godot import: {text}; nothing was deleted", file=sys.stderr)
    sys.exit(2)


def at(name):
    """The arguments that name OUT/name for an os call: relative to OUT's descriptor, or a path."""
    return (name, {"dir_fd": OUT_FD}) if OUT_FD is not None else (os.path.join(out, name), {})


def lstat_at(name, cleared=()):
    """lstat of OUT/name, or None when there is none; any other error refuses."""
    path, kw = at(name)
    try:
        return os.stat(path, follow_symlinks=False, **kw)
    except FileNotFoundError:
        return None
    except OSError as error:
        refuse(f"can't check {os.path.join(out, name)} ({error})", cleared)


def mine(st):
    return not hasattr(os, "getuid") or st.st_uid == os.getuid()


def read_mark():
    """The mark's lstat and record. It is only read: opened with O_NOFOLLOW after lstat shows a regular file of
    yours, and the opened file must be that very file (fstat). Refuses anything else."""
    st = lstat_at(MARK)
    if st is None:
        refuse(f"{os.path.join(out, MARK)} vanished while it was checked")
    if not stat.S_ISREG(st.st_mode):
        refuse(f"{os.path.join(out, MARK)} is a link or not a regular file")
    if not mine(st):
        refuse(f"{os.path.join(out, MARK)} belongs to another user")
    path, kw = at(MARK)
    try:
        fd = os.open(path, os.O_RDONLY | NOFOLLOW | NONBLOCK, **kw)
        with os.fdopen(fd, encoding="utf-8") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(opened.st_mode):
                refuse(f"{os.path.join(out, MARK)} changed while it was read")
            record = json.load(stream)
    except (OSError, ValueError) as error:
        refuse(f"{os.path.join(out, MARK)} can't be read as this step's mark ({error})")
    if not isinstance(record, dict) or record.get("tool") != MARK_TOOL or not isinstance(record.get("made"), dict):
        refuse(f"{os.path.join(out, MARK)} is not this step's mark")
    return st, record


def create(name, text, dir_fd=None, cleared=()):
    """Create name (in dir_fd, else OUT) with O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW: never an existing file, never
    through a link."""
    path, kw = (name, {"dir_fd": dir_fd}) if dir_fd is not None else at(name)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, 0o600, **kw)
    except OSError as error:
        refuse(f"can't create {name} in {out} ({error})", cleared)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(text)


def owned(name, entry):
    """True when OUT/name is the very folder this step made: opened with O_DIRECTORY|O_NOFOLLOW, the open folder's
    device and inode are the recorded ones, and its owner file, opened from that folder's descriptor with
    O_NOFOLLOW|O_NONBLOCK, is a regular file of yours holding the recorded nonce. A reused inode alone can't pass.
    (Windows, which can't open a folder: the same checks by path.)"""
    if not (isinstance(entry, list) and len(entry) == 3 and isinstance(entry[2], str) and entry[2]):
        return False
    path, kw = at(name)
    folder = None
    try:
        if USE_DIR_FD:
            folder = os.open(path, os.O_RDONLY | DIRECTORY | NOFOLLOW, **kw)
            st = os.fstat(folder)
        else:  # Windows: a folder can't be opened; checked by path
            st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode) or [st.st_dev, st.st_ino] != entry[:2]:
            return False
        if USE_DIR_FD:
            fd = os.open(OWNER, os.O_RDONLY | NOFOLLOW | NONBLOCK, dir_fd=folder)
        else:
            owner = os.path.join(path, OWNER)
            if not stat.S_ISREG(os.lstat(owner).st_mode):
                return False
            fd = os.open(owner, os.O_RDONLY)
        with os.fdopen(fd, encoding="utf-8") as stream:
            nst = os.fstat(stream.fileno())
            return stat.S_ISREG(nst.st_mode) and mine(nst) and stream.read(200).strip() == entry[2]
    except (OSError, ValueError):
        return False
    finally:
        if folder is not None:
            os.close(folder)


def make_owned(name, cleared):
    """Make OUT/name with an owner file holding a fresh nonce; return its record [device, inode, nonce]."""
    path, kw = at(name)
    nonce = secrets.token_hex(16)
    try:
        os.mkdir(path, **kw)
        if not USE_DIR_FD:  # Windows: a folder can't be opened; made and checked by path
            create(os.path.join(name, OWNER), nonce + "\n", cleared=cleared)
            st = os.lstat(path)
            return [st.st_dev, st.st_ino, nonce]
        folder = os.open(path, os.O_RDONLY | DIRECTORY | NOFOLLOW, **kw)
    except OSError as error:
        refuse(f"can't make {os.path.join(out, name)} ({error})", cleared)
    try:
        create(OWNER, nonce + "\n", dir_fd=folder, cleared=cleared)
        st = os.fstat(folder)
    finally:
        os.close(folder)
    return [st.st_dev, st.st_ino, nonce]


def remove_owned(name):
    if RMTREE_DIR_FD:
        shutil.rmtree(name, dir_fd=OUT_FD)
    else:
        shutil.rmtree(os.path.join(out, name))


def claim():
    """Check what an earlier run left in OUT, delete only the folders it made (both device and inode and the owner
    nonce must match the mark), make them anew and record them. Signals are held throughout."""
    with held():
        old = read_mark() if lstat_at(MARK) is not None else None
        made = old[1]["made"] if old else {}
        for name in OWNED:
            st = lstat_at(name)
            if st is None:
                continue
            if not stat.S_ISDIR(st.st_mode):
                refuse(f"{os.path.join(out, name)} is a link or not a folder")
            if not owned(name, made.get(name)):
                refuse(f"{os.path.join(out, name)} exists and this step did not make it (its mark and owner file "
                       "don't match that folder); give an empty or new folder")
        cleared = []
        for name in OWNED:
            if lstat_at(name, cleared) is None:
                continue
            try:
                remove_owned(name)
            except OSError as error:
                refuse(f"can't clear {os.path.join(out, name)} ({error})", cleared + [f"part of {name}"])
            cleared.append(name)
        record = {"tool": MARK_TOOL, "made": {name: make_owned(name, cleared) for name in OWNED}}
        text = json.dumps(record) + "\n"
        if old is None:
            create(MARK, text, cleared=cleared)
            return
        new = f"{MARK}.{secrets.token_hex(8)}.new"
        create(new, text, cleared=cleared)
        st = lstat_at(MARK, cleared)
        if st is None or not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != (old[0].st_dev, old[0].st_ino):
            refuse(f"{os.path.join(out, MARK)} changed while this step ran; the new record is in "
                   f"{os.path.join(out, new)}", cleared)
        try:
            if OUT_FD is not None:
                os.rename(new, MARK, src_dir_fd=OUT_FD, dst_dir_fd=OUT_FD)
            else:
                os.replace(os.path.join(out, new), os.path.join(out, MARK))
        except OSError as error:
            refuse(f"can't record the mark ({error})", cleared)


given = sys.argv[1]
out = os.path.realpath(given)
if os.path.abspath(given) != out:
    print(f"godot import: {os.path.abspath(given)} has a link in its path (it is {out}); give the folder's real "
          "path; nothing was deleted", file=sys.stderr)
    sys.exit(2)
try:
    os.makedirs(out, exist_ok=True)
    OUT_FD = os.open(out, os.O_RDONLY | DIRECTORY | NOFOLLOW) if USE_DIR_FD else None
except OSError as error:
    print(f"godot import: can't open {out} as a folder ({error}); nothing was deleted", file=sys.stderr)
    sys.exit(2)
if os.path.realpath(out) != out:
    refuse(f"{out} became a link")
claim()
src = os.path.join(out, "src")
project = os.path.join(out, "project")
logs = os.path.join(src, "logs")  # inside a folder this run made, so no log is ever written through a link
os.makedirs(logs)
blender = shutil.which("blender")
godot = os.environ.get("SPINDLE_GODOT") or shutil.which("godot")
if not blender or not godot:
    sys.exit(f"godot import: needs blender and godot (found {blender}, {godot})")


def private_env(home):
    """The environment for Blender and Godot: everything as given, except a home and settings folders of their own
    and no BLENDER_USER_* variables."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in BLENDER_USER_VARS}
    env["HOME"] = home
    folders = {"XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data", "XDG_CACHE_HOME": "cache",
               "XDG_STATE_HOME": "state", "PYTHONUSERBASE": "python"}
    if os.name == "nt":
        env["USERPROFILE"] = home
        folders.update(APPDATA=os.path.join("AppData", "Roaming"), LOCALAPPDATA=os.path.join("AppData", "Local"))
    for key, sub in folders.items():
        env[key] = os.path.join(home, sub)
        os.makedirs(env[key], exist_ok=True)
    return env


def die_with_step():
    """Linux: a preexec function that has the kernel SIGKILL the child when this step dies (PR_SET_PDEATHSIG), and
    ends the child at once if the step is already gone; if prctl fails it warns and goes on. None elsewhere."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import ctypes
        prctl = ctypes.CDLL(None, use_errno=True).prctl
    except (ImportError, OSError, AttributeError):
        return None
    step = os.getpid()

    def preexec():
        if prctl(1, int(signal.SIGKILL), 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
            os.write(2, b"godot import: warning: PR_SET_PDEATHSIG failed; this child won't die with the step\n")
        if os.getppid() != step:
            os._exit(125)
    return preexec


env = private_env(os.path.join(src, "home"))
checks = 0
failures = []


def check(condition, text):
    global checks
    checks += 1
    if not condition:
        failures.append(text)
        print("FAIL:", text)


def tail(log):
    with open(log, encoding="utf-8", errors="replace") as stream:
        return stream.read()[-2000:]


def open_log(log):
    """A log, opened with O_WRONLY|O_CREAT|O_TRUNC|O_NOFOLLOW; a link or anything but a regular file exits 2."""
    try:
        fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | NOFOLLOW | NONBLOCK, 0o644)
    except OSError as error:
        print(f"godot import: can't write the log {log} ({error})", file=sys.stderr)
        sys.exit(2)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        print(f"godot import: the log {log} is not a regular file", file=sys.stderr)
        sys.exit(2)
    return os.fdopen(fd, "w", encoding="utf-8")


def stop(proc):
    """Stop one child of this step: terminate, GRACE seconds, then kill. Call it with signals held."""
    if proc.returncode is not None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=GRACE)
        except subprocess.TimeoutExpired:
            proc.kill()
    proc.wait()


def run(cmd, log):
    """Run one tool into its log. Signals are held for the whole run and this loop acts on them itself: it polls the
    child, and on a signal or the timeout it stops the child, then exits. So no signal ever raises inside
    subprocess's own wait (one raised there can leave Popen's internal lock taken, and the stop's wait then hangs
    for good), and there is no moment between the wait and the stop when the child is in nobody's charge."""
    with open_log(log) as stream, held():
        proc = subprocess.Popen(cmd, stdout=stream, stderr=subprocess.STDOUT, env=env, preexec_fn=die_with_step())
        timed_out = False
        try:
            end = time.monotonic() + TIMEOUT
            while proc.poll() is None and held.pending is None:
                if time.monotonic() >= end:
                    timed_out = True
                    break
                time.sleep(0.05)
        finally:  # a signal, the timeout or anything else: never leave the child running
            stop(proc)
        if held.pending is not None:
            exit_on(held.pending)
        if timed_out:
            print(tail(log))
            sys.exit(f"godot import: {' '.join(cmd[:4])} ... timed out after {TIMEOUT:g} s and was stopped "
                     f"(log: {log})")
        code = proc.returncode
    if code:
        print(tail(log))
        sys.exit(f"godot import: {' '.join(cmd[:4])} ... exited {code} (log: {log})")


def cli(name, *args):
    run([blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P",
         os.path.join(ROOT, "spindle", "core", "cli.py"), "--"] + list(args), os.path.join(logs, f"{name}.log"))


def import_problem(name):
    """Why Godot's import of res://name is not usable, or None. Godot exits 0 when an import fails and records the
    failure as valid=false in the .import file, without the imported resource."""
    meta = os.path.join(project, name + ".import")
    if not os.path.isfile(meta):
        return "no .import file"
    sections, section = {}, None
    with open(meta, encoding="utf-8", errors="replace") as stream:
        for line in stream:
            line = line.strip()
            if line.startswith("[") and line.endswith("]"):
                section = sections.setdefault(line[1:-1], {})
            elif section is not None and "=" in line:
                key, value = line.split("=", 1)
                section[key.strip()] = value.strip()
    remap, deps = sections.get("remap", {}), sections.get("deps", {})
    if remap.get("valid") == "false":
        return "the import failed (valid=false)"
    dest = re.findall(r'"res://([^"]+)"', deps.get("dest_files", ""))
    if not remap.get("path") or not dest:
        return "no imported resource is named"
    lost = [d for d in dest if not os.path.isfile(os.path.join(project, d))]
    return f"imported files missing: {lost}" if lost else None


# Clips at three rates, each one second long, on a rig and on a camera (the last key is at 1 s).
RATES = {"walk15": 15, "sway30": 30, "jitter60": 60}


def timing_scene():
    anims = [{"name": name, "skeleton": 0, "fps": fps, "tracks": [
        {"bone": "root", "frames": list(range(fps + 1)), "location": [[f % 2, 0, 0] for f in range(fps + 1)]}]}
        for name, fps in RATES.items()]
    anims.append({"name": "dolly30", "object": 1, "fps": 30,
                  "tracks": [{"frames": [0, 9, 30], "location": [[0, 1, 5], [1, 1, 5], [3, 1, 5]]}]})
    return {"schema": "spindle/scene", "version": 1, "name": "timing", "units": {"up": "Y", "scale": 1.0},
            "skeletons": [{"name": "chain", "bones": [
                {"name": "root", "parent": None, "matrix": fixture.translation(0, 0, 0), "length": 1.0}]}],
            "animations": anims,
            "objects": [{"name": "rig", "skeleton": 0}, {"name": "cam", "camera": {"yfov": 0.8}}]}


core_scene = fixture.write(os.path.join(src, "core"))
timing = os.path.join(src, "timing")
os.makedirs(timing, exist_ok=True)
with open(os.path.join(timing, "scene.json"), "w", encoding="utf-8") as stream:
    json.dump(timing_scene(), stream)
game = kz3_fixture.write(os.path.join(src, "kz3"))
skin = os.path.join(src, "skin")
os.makedirs(skin, exist_ok=True)
with open(os.path.join(skin, "scene.json"), "w", encoding="utf-8") as stream:
    json.dump(skin_check.scene(), stream)
level = test_rc_hd_level.write_level(os.path.join(src, "rc"), test_rc_hd_level.engine_blob(),
                                     test_rc_hd_level.vram_blob())

cli("core", "scene", core_scene, os.path.join(project, "core.glb"), "--cameras")
cli("timing", "scene", os.path.join(timing, "scene.json"), os.path.join(project, "timing.glb"), "--cameras")
cli("kz3", "read", "kz3.level", os.path.join(game, "level.core"), os.path.join(project, "kz3.glb"),
    "--option", f"rtti={os.path.join(game, 'rtti.json')}", "--option", f"shared={os.path.join(game, 'shared.core')}",
    "--option", f"textures={os.path.join(src, 'tex-kz3')}")
cli("rc1", "read", "rc.level", level, os.path.join(project, "rc1.glb"), "--option", "game=rc1",
    "--option", f"texture_dir={os.path.join(src, 'tex-rc1')}")
cli("skin", "scene", os.path.join(skin, "scene.json"), os.path.join(project, "skin.glb"))

# The two-joint skin's sampled poses, read from the export's own keys, for godot_check.gd to set on the skeleton.
try:
    poses = skin_check.gltf_poses(*glb.load(os.path.join(project, "skin.glb")))
except (ValueError, KeyError, IndexError, OSError) as error:
    poses = None
    check(False, f"skin.glb: the sampled poses can't be read from the export ({error})")
if poses is not None:
    with open(os.path.join(project, "skin.poses.json"), "w", encoding="utf-8") as stream:
        json.dump(poses, stream)

with open(os.path.join(project, "project.godot"), "w", encoding="utf-8") as stream:
    stream.write('config_version=5\n\n[application]\n\nconfig/name="spindle-import-check"\n')
shutil.copy(os.path.join(HERE, "godot_check.gd"), os.path.join(project, "godot_check.gd"))
scenes = ["core.glb", "timing.glb", "kz3.glb", "rc1.glb"]
scenes.append("skin.glb")
run([godot, "--headless", "--path", project, "--import"], os.path.join(logs, "godot-import.log"))
for name in scenes:
    problem = import_problem(name)
    check(problem is None, f"Godot imported {name}: {problem}")
log = os.path.join(logs, "godot-check.log")
run([godot, "--headless", "--path", project, "--script", "res://godot_check.gd", "--"] + scenes, log)
with open(log, encoding="utf-8", errors="replace") as stream:
    line = next((x for x in stream if x.startswith("SPINDLE_GODOT ")), None)
check(line is not None, f"godot_check.gd printed its result (log: {log})")
if line is None:
    sys.exit(1)
result = json.loads(line[len("SPINDLE_GODOT "):])


def nodes(scene):
    """path -> facts: a node's path is unique in its scene, its name need not be."""
    return {n["path"]: n for n in result[scene]["nodes"]}


def named(scene, *names):
    """The one node called any of names (glTF node names arrive as Godot node names, "." may become "_"), or None
    and a failed check when there is none or more than one."""
    names = list(dict.fromkeys(names))
    found = [n for n in nodes(scene).values() if n["name"] in names]
    check(len(found) == 1, f"{scene}: exactly one node named {' or '.join(names)}, found {[n['path'] for n in found]}")
    return found[0] if len(found) == 1 else None


def extras(node):
    return node["meta"].get("extras", {})


def close(a, b, tol=1e-3):
    return abs(a - b) <= tol


# The core fixture: crate.0 and crate.1 share one mesh (crate.2 has its own colour copy), extras arrive, the column is bound to the rig, clips keep their
# lengths, and crate.1's colours point at the sidecar beside the GLB.
crates = [named("core.glb", f"crate.{i}", f"crate_{i}") for i in range(3)]
check(all(crates), f"core.glb: crates among {sorted(nodes('core.glb'))}")
if all(crates):
    check(crates[0]["mesh"] and crates[0]["mesh"] == crates[1]["mesh"],
          f"core.glb: crate.0 and crate.1 share one Mesh: {[c['mesh'] for c in crates]}")
    check(crates[2]["mesh"] and crates[2]["mesh"] != crates[0]["mesh"],
          f"core.glb: crate.2's colour copy is its own Mesh: {[c['mesh'] for c in crates]}")
    check(extras(crates[0]).get("kind") == "crate" and extras(crates[0]).get("id") == 0,
          f"core.glb: crate.0 metadata {crates[0]['meta']}")
    colours = extras(crates[1]).get("spindle_instance_colors", {})
    check(isinstance(colours, dict) and colours.get("file") and
          os.path.isfile(os.path.join(project, colours.get("file", ""))),
          f"core.glb: crate.1's colour sidecar {colours} sits beside the GLB")
column = next((n for n in result["core.glb"]["nodes"] if n["class"] == "MeshInstance3D" and n["skin"]), None)
check(column is not None, "core.glb: a skinned MeshInstance3D")
if column:
    skeleton = next((n for n in result["core.glb"]["nodes"] if n["path"] == column["skeleton"]), None)
    check(skeleton is not None and skeleton.get("bones") == ["root", "mid", "tip"],
          f"core.glb: the column's skeleton {column['skeleton']} has root, mid, tip: {skeleton}")
    check(column["skin_binds"] == 3, f"core.glb: the column's skin binds 3 bones, got {column['skin_binds']}")
want = {a["name"]: max(f for t in a["tracks"] for f in t["frames"]) / a["fps"] for a in fixture.scene()["animations"]}
got = result["core.glb"]["animations"]
for name, length in want.items():
    check(name in got and close(got[name], length), f"core.glb: {name} lasts {got.get(name)} s, expected {length:.4f}")

# Clips at 15, 30 and 60 fps all last one second.
got = result["timing.glb"]["animations"]
for name in list(RATES) + ["dolly30"]:
    check(name in got and close(got[name], 1.0), f"timing.glb: {name} lasts {got.get(name)} s, expected 1.0")

# Killzone 3: the quad is one Mesh for both crates and the multi-part object's first part, the LOD sheet another for
# the LOD object and the second part; the root's extras arrive.
quad = [named("kz3.glb", n, n.replace("_", ".")) for n in ("crate_1", "crate_2", "multi_0")]
sheet = [named("kz3.glb", n, n.replace("_", ".")) for n in ("lod", "multi_1")]
check(all(quad) and quad[0]["mesh"] and len({q["mesh"] for q in quad}) == 1,
      f"kz3.glb: crate_1, crate_2 and multi.0 share one Mesh: {[q and q.get('mesh') for q in quad]}")
check(all(sheet) and sheet[0]["mesh"] and sheet[0]["mesh"] == sheet[1]["mesh"] != (quad[0] or {}).get("mesh"),
      f"kz3.glb: lod and multi.1 share another Mesh: {[s and s.get('mesh') for s in sheet]}")
root = named("kz3.glb", "level")
check(root is not None and extras(root).get("kz3_instances_placed") == 4, f"kz3.glb: root metadata {root}")

# R&C: the two instances of the placed Tie share one Mesh and keep their source matrix in their extras.
rc1 = result["rc1.glb"]["nodes"]
ties = [n for n in rc1 if n["class"] == "MeshInstance3D" and n["name"].startswith("Tie_")]
check(len(ties) == 2 and ties[0]["mesh"] and ties[0]["mesh"] == ties[1]["mesh"],
      f"rc1.glb: two Tie instances share one mesh: {[(t['name'], t['mesh']) for t in ties]}")
check(all(isinstance(extras(t).get("source_matrix"), str) for t in ties), f"rc1.glb: Tie metadata {ties[:1]}")

# The two-joint skin: Godot's own skeleton, skin and mesh arrays, posed at the sampled keys, against the reference.
skinned = [n for n in result.get("skin.glb", {}).get("nodes", []) if "skin_check" in n]
check(len(skinned) == 1, f"skin.glb: one skinned MeshInstance3D, found {len(skinned)}")
if len(skinned) == 1:
    try:
        outcome = skin_check.check(skin_check.godot_view(skinned[0]["skin_check"]))
    except (ValueError, KeyError, IndexError, TypeError) as error:
        outcome = None
        check(False, f"skin.glb: Godot's skin facts can't be read ({error}): {skinned[0]['skin_check']}"[:2000])
    if outcome is not None:
        for line in skin_check.report(outcome, "skin.glb (Godot)"):
            print(line)
        check(outcome["ok"], "skin.glb: Godot's import fails the two-joint skin check (lines above)")

print(f"godot import: {'FAIL' if failures else 'PASS'} ({checks} checks, {len(failures)} failed)")
sys.exit(1 if failures else 0)
