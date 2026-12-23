"""Killzone 3 readers. The format notes, options and open points are in docs/formats-kz3.md.

kz3.level reads one level core (from the game's data_ps3.psarc, or extracted) with the RTTI schema dumped from the
player's own executable, and returns its placed static meshes, materials and textures as a neutral scene.
"""
import os

from ...core.registry import Inputs, Option, Reader
from . import level as _level
from .rttibin import FormatError, Schema, decode
from .sources import ArchiveSource, FileSource

OPTIONS = {
    "rtti": Option("RTTI schema JSON dumped from your own executable (or set SPINDLE_KZ3_RTTI). Required.",
                   required=True, env="SPINDLE_KZ3_RTTI", kind="file", label="RTTI schema"),
    "entry": Option("with a .psarc input: the level core's path inside the archive. Required for archives.",
                    required_for=(".psarc",), label="Archive entry"),
    "shared": Option("cores that hold externally referenced objects (textures, meshes): archive paths for a .psarc "
                     "input, file paths otherwise; separated by ';'", label="Shared cores"),
    "textures": Option("folder for the decoded textures (DDS); must be outside the input's folder. Without it, "
                       "materials keep their sampler list but get no images", kind="folder", label="Texture folder"),
    "occluders": Option("1 to keep depth-only (occluder) primitives; default 0", default="0", choices=("0", "1")),
}


def _outside(folder, path):
    folder, base = os.path.realpath(folder), os.path.realpath(os.path.dirname(os.path.abspath(path)))
    return os.path.commonpath([folder, base]) != base


def read_level(path, options):
    rtti = options.get("rtti") or os.environ.get("SPINDLE_KZ3_RTTI")
    if not rtti:
        raise FormatError("kz3.level needs the RTTI schema: --option rtti=PATH (see docs/formats-kz3.md)")
    schema = Schema(rtti)
    texture_dir = options.get("textures")
    if texture_dir:
        if not _outside(texture_dir, path):
            raise FormatError("the textures folder must be outside the input's folder (readers never write there)")
        os.makedirs(texture_dir, exist_ok=True)
        texture_dir = os.path.realpath(texture_dir)
    archive = path.lower().endswith(".psarc")
    if archive:
        if not options.get("entry"):
            raise FormatError("a .psarc input needs --option entry=<path of the level core in the archive>")
        source, main = ArchiveSource(path), options["entry"]
    else:
        source, main = FileSource(path), path
    shared = [s for s in options.get("shared", "").split(";") if s.strip()]
    try:
        files = []
        for k, name in enumerate([main] + shared):
            label, data = source.core(name)
            try:
                core = decode(data, schema)
            except FormatError as error:
                raise FormatError(f"{label}: {error}") from None
            files.append(_level.LoadedFile(f"f{k}", label, core, lambda n=name: source.stream(n)))
        stem = os.path.basename(files[0].name)
        stem = stem[:-5] if stem.lower().endswith(".core") else stem
        try:
            level = _level.Level(files, texture_dir, options.get("occluders", "0") == "1")
            scene = level.build(stem)
        except KeyError as error:
            raise FormatError(f"{files[0].name}: an object has no member {error}; the RTTI schema doesn't fit this "
                              "level") from None
        except (TypeError, AttributeError) as error:  # a member declared with another type decodes to another value
            raise FormatError(f"{files[0].name}: a member of an object has another type than the reader expects "
                              f"({error}); the RTTI schema doesn't fit this level") from error
        # Streams are read lazily: keep the source open until the scene is built.
        summary = ", ".join(f"{k} {v}" for k, v in sorted(level.counts.items()))
        print(f"kz3.level: {stem}: {summary}")
        return scene
    finally:
        source.close()


STREAM_ENDINGS = (".corestream", ".CoreStream", ".CORESTREAM")  # sources.FileSource.stream


def level_inputs(path, options):
    """What a kz3.level read depends on (registry.Inputs). The source is the main core's name (it names the scene's
    root and kz3_source) and the shared cores' names; for an archive, the archive's name, the entry and the shared
    entries. Files: the archive, or each core with its .corestream companions, present or not."""
    shared = [s.strip() for s in (options.get("shared") or "").split(";") if s.strip()]
    if path.lower().endswith(".psarc"):
        names = [options.get("entry") or ""] + shared
        return Inputs(f"{os.path.basename(path)}: " + "; ".join(names), (path,))
    cores = [path] + shared
    files = []
    for core in cores:
        files.append(core)
        files += [os.path.splitext(core)[0] + ending for ending in STREAM_ENDINGS]
    return Inputs("; ".join(os.path.basename(c) for c in cores), tuple(files))


def register_readers(registry):
    registry.add(Reader(id="kz3.level", title="kz3", label="Killzone 3 level core",
                        extensions=(".core", ".psarc"), read=read_level, options=dict(OPTIONS), inputs=level_inputs,
                        description="Placed static meshes, materials and DXT textures of one level core"))
