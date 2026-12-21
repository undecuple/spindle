"""The conversion cache for batch runs: a job whose inputs, options and tool version are unchanged is not converted
again; its outputs come back from the cache. Plain Python (standard library only); used by batch.py.

A job's key is the SHA-256 of:
- the tool version: Spindle's version, a hash of the source files that run the job (spindle/core, plus the
  reader's own title package) and the Blender version;
- what the job does: reader id or scene build, options, the output's and the .blend's file names (an export names
  its sidecar file inside the glTF), and, when a .blend is saved, the input's absolute path (a .blend records
  absolute texture paths);
- the source's identity and every file the reader may open, as it declares them (registry.Inputs: a missing
  optional companion is recorded as missing); for a reader that declares nothing, and a scene build, the input's
  file name and the input with its same-stem companions (LEVEL.corestream beside LEVEL.core), or every file under
  an input folder; every option value that names an existing file (a ';' list is split), with its companions; for
  a scene build, the scene's texture files;
- KEY_VERSION, so keys made by an earlier Spindle are never matched again;
- every SPINDLE_* environment variable, and the content of any file one names.

An entry holds copies of the job's outputs: the .glb, its instance-colour sidecar, the .blend, and, for a reader
job, the texture files the reader used ("texture" for one it created, "shared texture" for one it found in place
with the same bytes), all with their SHA-256. A hit checks every copy against its hash; an entry that fails is
removed and the job converted again. outputs.json in the cache folder records every file the cache put in place
(a build wrote it, or a hit copied it) and its hash: only such a file, unchanged since, is replaced or removed by
a later run, and only once that run's new outputs have passed (batch.py builds into staging). A file that was
already in place with the right bytes (a copy made by hand, a texture another job wrote) is never recorded. Any
other existing output is left alone, and the job is an error, as without the cache.

Layout: CACHE/entries/KEY[:2]/KEY/{entry.json, 0, 1, ...} and CACHE/outputs.json. Entries are written to a
temporary folder and renamed into place. The folder may be deleted at any time; run one batch per cache folder
at a time.
"""
import hashlib
import json
import os
import re
import shutil
import sys
import uuid

ENTRY_FORMAT = "spindle/cache-entry"
# Version of what goes into a key. 2: the reader's declared source identity and inputs (registry.Inputs), missing
# optional companions included; keys made before it are never matched again.
KEY_VERSION = 2
# Roles of the files a build itself writes. A "shared texture" was already in place, with the same bytes, before
# the build: it is stored in the entry but never becomes the cache's own.
WRITTEN_ROLES = ("output", "sidecar", "blend", "texture")
FORMAT_VERSION = 1
SPINDLE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_folder():
    """The user's cache folder: $XDG_CACHE_HOME/spindle/conversions, ~/Library/Caches/... or %LOCALAPPDATA%\\..."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Caches")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "spindle", "conversions")


def sha256_file(path):
    sha = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def spindle_version(root=SPINDLE):
    with open(os.path.join(root, "blender_manifest.toml"), encoding="utf-8") as stream:
        match = re.search(r'^version\s*=\s*"([^"]+)"', stream.read(), re.M)
    return match.group(1) if match else "unknown"


def source_hash(title=None, root=SPINDLE):
    """SHA-256 over the Python sources a job runs: spindle/core, spindle/formats/__init__.py and, for a reader job,
    spindle/formats/TITLE. A change in another title's reader does not touch this hash."""
    folders = [os.path.join(root, "core")]
    if title:
        folders.append(os.path.join(root, "formats", title))
    files = [os.path.join(root, "formats", "__init__.py")]
    for folder in folders:
        for base, dirs, names in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            files += [os.path.join(base, n) for n in sorted(names) if n.endswith(".py")]
    sha = hashlib.sha256()
    for path in files:
        if os.path.isfile(path):
            sha.update(os.path.relpath(path, root).replace(os.sep, "/").encode() + b"\0")
            sha.update(sha256_file(path).encode() + b"\0")
    return sha.hexdigest()


def blender_identity(blender, runner):
    """Blender's version and build hash lines, from `blender --version`."""
    out = runner([blender, "-b", "--factory-startup", "--version"], capture_output=True, text=True,
                 timeout=300).stdout or ""
    lines = [line.strip() for line in out.splitlines() if line.startswith("Blender ") or "build hash" in line]
    return " | ".join(lines) or "unknown Blender"


def sidecar_path(output):
    """The instance-colour sidecar an export to output writes (export.sidecar_path, without Blender)."""
    return os.path.splitext(output)[0] + ".instance-colors.bin"


class Stats:
    def __init__(self):
        self.jobs = self.up_to_date = self.restored = self.misses = self.corrupt = self.stored = 0

    def line(self):
        hits = self.up_to_date + self.restored
        return (f"cache: {self.jobs} jobs: {hits} hits ({self.up_to_date} up to date, {self.restored} restored), "
                f"{self.misses} misses, {self.corrupt} damaged entries redone, {self.stored} stored")


class CacheError(Exception):
    """An existing file the cache did not write (or that changed since) stands where a job's output goes."""


class Cache:
    def __init__(self, folder, tool=None, blender="blender", runner=None, rebuild=False, readers=None):
        """tool: a fixed tool-version string (tests); by default Spindle's version, its sources and Blender's.
        readers: a registry.Registry for the readers' declared inputs (tests); by default every format's."""
        self.folder = os.path.abspath(folder)
        self.rebuild = rebuild
        self.stats = Stats()
        self._tool, self._blender, self._runner = tool, blender, runner
        self._readers = readers
        self._blender_id = None
        self._hashes = {}
        os.makedirs(os.path.join(self.folder, "entries"), exist_ok=True)
        self.index_path = os.path.join(self.folder, "outputs.json")
        self.index = self._load_index()

    # --- Keys --------------------------------------------------------------------------------------------------

    def tool(self, title):
        if self._tool is not None:
            return self._tool
        if self._blender_id is None:
            self._blender_id = blender_identity(self._blender, self._runner)
        return f"spindle {spindle_version()}; sources {source_hash(title)}; {self._blender_id}"

    def hash(self, path):
        """A file's SHA-256, hashed once per run."""
        real = os.path.realpath(path)
        if real not in self._hashes:
            self._hashes[real] = sha256_file(real)
        return self._hashes[real]

    def _file_inputs(self, label, path, skip):
        """[(label, sha)] for a file and its companions (same folder, same stem), or every file under a folder."""
        path = os.path.abspath(path)
        out = []
        if os.path.isdir(path):
            for base, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    full = os.path.join(base, name)
                    if os.path.isfile(full) and full not in skip:
                        out.append((f"{label}/{os.path.relpath(full, path).replace(os.sep, '/')}", self.hash(full)))
            return out
        out.append((label, self.hash(path)))
        folder, name = os.path.split(path)
        stem = name.split(".", 1)[0]
        for other in sorted(os.listdir(folder)):
            full = os.path.join(folder, other)
            if (other != name and other.startswith(stem + ".") and os.path.isfile(full) and full not in skip):
                out.append((f"{label} companion {other[len(stem):]}", self.hash(full)))
        return out

    @staticmethod
    def _registry_module():
        root = os.path.dirname(SPINDLE)
        if root not in sys.path:  # batch.py run as a script imports this module on its own
            sys.path.insert(0, root)
        from spindle.core import registry
        return registry

    def _registry(self):
        """The readers, for their declared inputs: the registry given, or every format loaded into a private one."""
        if self._readers is None:
            registry = self._registry_module()
            self._readers = registry.Registry()
            registry.load_formats(target=self._readers)
        return self._readers

    def declared(self, reader_id, path, options):
        """The reader's declared Inputs for this job (registry.declared_inputs): its source identity and every file
        it may open. A scene build, or a reader that declares nothing (or isn't known here), gets the default: the
        input's name, the input and its same-stem companions."""
        module, reader = self._registry_module(), None
        if reader_id:
            try:
                reader = self._registry().get(reader_id)
            except ValueError:  # not a reader of this Spindle (a stand-in in tests): the default
                reader = None
        try:
            return module.declared_inputs(reader, path, options)
        except (OSError, ValueError):
            return module.declared_inputs(None, path, options)

    def _declared_files(self, declared, input_path, skip):
        """[(label, sha or "missing")] for every declared file, labelled by its path relative to the input's folder
        (so a moved copy of the same files keeps its key); a folder stands for every file under it."""
        input_path = os.path.abspath(input_path)
        base = os.path.dirname(input_path)
        out = []
        for path in declared.files:
            path = os.path.abspath(path)
            if path in skip:
                continue
            label = "input" if path == input_path else "input " + os.path.relpath(path, base).replace(os.sep, "/")
            if os.path.isdir(path):
                out += self._file_inputs(label, path, skip)
            else:
                out.append((label, self.hash(path) if os.path.isfile(path) else "missing"))
        return out

    def key(self, job):
        """The job's cache key (hex SHA-256) and what went into it."""
        output = os.path.abspath(job["output"])
        blend = os.path.abspath(job["blend"]) if job.get("blend") else None
        skip = {p for p in (output, blend, sidecar_path(output)) if p}
        reader = job.get("reader")
        options = {str(k): str(v) for k, v in sorted((job.get("options") or {}).items())}
        declared = self.declared(reader, job["input"], options)
        inputs = self._declared_files(declared, job["input"], skip)
        for key, value in options.items():
            for i, part in enumerate(value.split(";")):
                if part.strip() and os.path.isfile(part.strip()):
                    inputs += self._file_inputs(f"option {key} {i}", part.strip(), skip)
        env = {k: v for k, v in sorted(os.environ.items()) if k.startswith("SPINDLE_")}
        for key, value in env.items():
            if os.path.isfile(value):
                inputs += self._file_inputs(f"env {key}", value, skip)
        if not reader:
            inputs += self._scene_textures(job["input"])
        parts = {"key": KEY_VERSION, "format": FORMAT_VERSION,
                 "tool": self.tool(reader.split(".", 1)[0] if reader else None),
                 "kind": "read" if reader else "scene", "reader": reader, "options": options,
                 "source": declared.source,
                 "output name": os.path.basename(output), "blend name": os.path.basename(blend) if blend else None,
                 "input path": os.path.abspath(job["input"]) if blend else None, "env": env, "inputs": inputs}
        text = json.dumps(parts, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest(), parts

    def _scene_textures(self, scene_path):
        """A scene build's texture files, which are inputs of the build."""
        try:
            with open(scene_path, encoding="utf-8") as stream:
                scene = json.load(stream)
        except (OSError, ValueError):
            return []
        folder = os.path.dirname(os.path.abspath(scene_path))
        out = []
        textures = scene.get("textures") if isinstance(scene, dict) else None
        for i, tex in enumerate(textures if isinstance(textures, list) else []):
            path = tex.get("path") if isinstance(tex, dict) else None
            if not isinstance(path, str):
                continue
            full = path if os.path.isabs(path) else os.path.join(folder, path)
            out.append((f"texture {i} {path}", self.hash(full) if os.path.isfile(full) else "missing"))
        return out

    # --- Entries -----------------------------------------------------------------------------------------------

    def entry_dir(self, key):
        return os.path.join(self.folder, "entries", key[:2], key)

    def lookup(self, key):
        """The entry's file list when it exists and every copy matches its hash; None otherwise. A damaged entry
        is removed and counted."""
        folder = self.entry_dir(key)
        if not os.path.isdir(folder):
            return None
        try:
            with open(os.path.join(folder, "entry.json"), encoding="utf-8") as stream:
                entry = json.load(stream)
            if entry.get("format") != ENTRY_FORMAT or entry.get("version") != FORMAT_VERSION or entry.get("key") != key:
                raise ValueError("not an entry for this key")
            for item in entry["files"]:
                stored = os.path.join(folder, item["stored"])
                if not os.path.isfile(stored) or sha256_file(stored) != item["sha256"]:
                    raise ValueError(f"{item['stored']} does not match its hash")
            return entry["files"]
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"cache: damaged entry {key[:16]} ({error}); converting again", flush=True)
            self.stats.corrupt += 1
            self._remove_entry(folder)
            return None

    def _remove_entry(self, folder):
        entries = os.path.join(self.folder, "entries")
        if os.path.commonpath([os.path.realpath(folder), os.path.realpath(entries)]) != os.path.realpath(entries):
            raise CacheError(f"refusing to remove {folder}: not inside the cache")
        shutil.rmtree(folder)

    def store(self, key, parts, files):
        """Copy files [(role, target path)] or [(role, target path, where the file is now)] into a new entry for
        key (the batch runner stores a build from its staging folder, before publishing it)."""
        final = self.entry_dir(key)
        temp = os.path.join(self.folder, "entries", f".new-{uuid.uuid4().hex}")
        os.makedirs(temp)
        items = []
        for i, (role, target, *source) in enumerate(files):
            source = source[0] if source else target
            shutil.copyfile(source, os.path.join(temp, str(i)))
            items.append({"role": role, "target": os.path.abspath(target), "stored": str(i),
                          "sha256": sha256_file(os.path.join(temp, str(i))), "size": os.path.getsize(source)})
        with open(os.path.join(temp, "entry.json"), "w", encoding="utf-8") as stream:
            json.dump({"format": ENTRY_FORMAT, "version": FORMAT_VERSION, "key": key, "files": items,
                       "made from": parts}, stream, indent=1, sort_keys=True)
        os.makedirs(os.path.dirname(final), exist_ok=True)
        if os.path.isdir(final):
            self._remove_entry(final)
        os.replace(temp, final)
        self.stats.stored += 1
        return items

    def restore(self, key, files, job):
        """Put an entry's files in place. Returns the number of files copied (0: everything was up to date).
        Only a file copied here becomes the cache's own: one already in place with the same bytes keeps whatever
        ownership it had, so a copy made by hand is never taken over."""
        targets = self.targets(files, job)
        for item, target in targets:
            if os.path.isfile(target) and sha256_file(target) == item["sha256"]:
                continue
            self.check_replaceable(target)
        copied = 0
        for item, target in targets:
            if os.path.isfile(target) and sha256_file(target) == item["sha256"]:
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            temp = f"{target}.spindle-cache-{uuid.uuid4().hex[:8]}"
            shutil.copyfile(os.path.join(self.entry_dir(key), item["stored"]), temp)
            os.replace(temp, target)
            self.record(target, item["sha256"], job)
            copied += 1
        return copied

    @staticmethod
    def targets(files, job):
        """Where each stored file goes for this job: the job's own output paths, a texture at its recorded path."""
        places = {"output": job["output"], "sidecar": sidecar_path(os.path.abspath(job["output"])),
                  "blend": job.get("blend")}
        return [(item, os.path.abspath(places.get(item["role"]) or item["target"])) for item in files]

    # --- What the cache put in place ---------------------------------------------------------------------------

    def _load_index(self):
        try:
            with open(self.index_path, encoding="utf-8") as stream:
                index = json.load(stream)
            return index if isinstance(index, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_index(self):
        temp = self.index_path + ".new"
        with open(temp, "w", encoding="utf-8") as stream:
            json.dump(self.index, stream, indent=1, sort_keys=True)
        os.replace(temp, self.index_path)

    def record(self, path, sha, job):
        self.index[os.path.abspath(path)] = {"sha256": sha, "job": os.path.abspath(job["output"])}

    def owned(self, path):
        """True when the cache put this file in place and it is unchanged since."""
        item = self.index.get(os.path.abspath(path))
        return bool(item) and os.path.isfile(path) and sha256_file(path) == item.get("sha256")

    def check_replaceable(self, path):
        if os.path.exists(path) and not self.owned(path):
            raise CacheError(f"{path} exists and the cache did not write it (or it changed since); "
                             "move it away or run without the cache")

    def job_files(self, job):
        """The files the cache put in place for this job and that are unchanged since (its own, to replace)."""
        output = os.path.abspath(job["output"])
        return [path for path, item in sorted(self.index.items()) if item.get("job") == output and self.owned(path)]

    def forget_job(self, job):
        """After a job's new outputs are published: drop what the index says about its earlier ones."""
        output = os.path.abspath(job["output"])
        for path, item in sorted(self.index.items()):
            if item.get("job") == output:
                del self.index[path]
