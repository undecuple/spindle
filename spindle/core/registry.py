"""The reader registry: how formats/<title>/ plug into the core.

A format package registers readers from its register_readers(registry) function:

    from ..core.registry import Option, Reader

    def read_level(path, options):
        ...                                   # parse the player's own file
        return scene                          # a dict in the neutral schema (core/schema.py)

    def register_readers(registry):
        registry.add(Reader(id="kz3.level", title="kz3", label="KZ3 level",
                            extensions=(".core",), read=read_level,
                            options={"rtti": Option("RTTI schema JSON", required=True, kind="file")},
                            description="..."))

Reader ids are "<title>.<name>", unique across all formats. read(path, options) gets the input path and a dict of
string options from the command line or the import dialog, and returns a scene dict; the core validates it before
building. Readers must not write into the input folder and must not hold or need decryption keys.

Each reader declares the options it takes (Option: help text, required or not, default, choices, how the import
dialog shows it). run_reader() is the one way the CLI and the import dialog call a reader: it checks the options
against the declaration first (check_options: unknown names, missing required options, values outside the choices),
then turns a refusal from the reader (a ValueError: malformed input, a value it cannot use) into ReaderError, so both
report one clear message and the CLI exits with 2.

A reader also declares what its result depends on, for the batch runner's conversion cache: inputs(path, options)
returns Inputs(source, files). source is the logical identity of what is read, in the terms the reader uses for its
output (for example a level core's file name, which names the scene's root): a renamed source is a different
conversion even with the same bytes. files lists every file the read may open, including optional companions that
are missing (their absence is part of the result). A reader that declares nothing gets declared_inputs()' default:
the input's name, the input itself and its same-stem companions.
"""
import importlib
import os
import pkgutil
import re
from dataclasses import dataclass, field
from typing import Callable

ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
OPTION_NAME = re.compile(r"[a-z][a-z0-9_]*")
KINDS = ("text", "file", "folder")


class RegistryError(ValueError):
    pass


class OptionError(RegistryError):
    """Options that do not fit the reader's declaration: unknown, missing or outside the choices."""


class ReaderError(RegistryError):
    """A reader refused its input or an option value (it raised ValueError)."""


@dataclass(frozen=True)
class Option:
    """One option a reader takes. Values are always strings, as from --option KEY=VALUE or the import dialog.

    help: one line for --help texts, the docs and the dialog.
    required: the reader cannot run without it. required_for: required only for inputs with these extensions
    (lower case, such as (".psarc",)). env: an environment variable that stands in for a missing required option.
    default: what the reader uses when the option is not given; shown, never filled in (the reader applies it).
    choices: the allowed values (lower case; matched case-insensitively). kind: how the dialog shows it: "text",
    "file" (a file path) or "folder" (a folder path). label: the dialog's name for it (default: from the name).
    """
    help: str = ""
    required: bool = False
    required_for: tuple = ()
    default: str = ""
    choices: tuple = ()
    kind: str = "text"
    env: str = ""
    label: str = ""

    def needed(self, path):
        """Whether this option must have a value for this input path."""
        return self.required or (bool(self.required_for) and
                                 str(path).lower().endswith(tuple(e.lower() for e in self.required_for)))


@dataclass(frozen=True)
class Inputs:
    """What one read depends on (see the module notes): source, the logical identity of what is read; files, every
    file the read may open, present or not."""
    source: str
    files: tuple = ()


@dataclass(frozen=True)
class Reader:
    id: str
    title: str
    label: str
    read: Callable
    extensions: tuple = ()
    description: str = ""
    options: dict = field(default_factory=dict)  # option name -> Option (a plain string is an optional text Option)
    inputs: Callable = None  # inputs(path, options) -> Inputs: the source identity and every file the read may open

    def __post_init__(self):
        if isinstance(self.options, dict):
            object.__setattr__(self, "options", {name: Option(help=o) if isinstance(o, str) else o
                                                 for name, o in self.options.items()})

    def matches(self, path):
        return not self.extensions or str(path).lower().endswith(tuple(e.lower() for e in self.extensions))


def _check_declaration(reader):
    if not isinstance(reader.options, dict):
        raise RegistryError(f"reader {reader.id!r}: options must be a dict of name -> Option")
    for name, option in reader.options.items():
        where = f"reader {reader.id!r} option {name!r}"
        if not isinstance(name, str) or not OPTION_NAME.fullmatch(name):
            raise RegistryError(f"{where}: names are lower case letters, digits and _")
        if not isinstance(option, Option):
            raise RegistryError(f"{where}: declare it with Option(...)")
        if option.kind not in KINDS:
            raise RegistryError(f"{where}: kind must be one of {', '.join(KINDS)}")
        if not isinstance(option.choices, tuple) or not all(isinstance(c, str) and c and c == c.lower()
                                                            for c in option.choices):
            raise RegistryError(f"{where}: choices must be a tuple of non-empty lower-case strings")
        if option.default and option.choices and option.default.lower() not in option.choices:
            raise RegistryError(f"{where}: default {option.default!r} is not one of its choices")


def same_stem(path):
    """A file and its companions in the same folder with the same stem (LEVEL.corestream beside LEVEL.core)."""
    path = os.path.abspath(path)
    folder, name = os.path.split(path)
    stem = name.split(".", 1)[0]
    try:
        others = sorted(os.listdir(folder))
    except OSError:
        others = []
    return [path] + [os.path.join(folder, o) for o in others if o != name and o.startswith(stem + ".")]


def declared_inputs(reader, path, options):
    """The reader's Inputs for this read, or the default: source the input's file name, files the input and its
    same-stem companions (a folder input: the folder, which stands for everything under it)."""
    path = os.path.abspath(path)
    default = Inputs(os.path.basename(path), (path,) if os.path.isdir(path) else tuple(same_stem(path)))
    if reader is None or reader.inputs is None:
        return default
    declared = reader.inputs(path, dict(options))
    if not isinstance(declared, Inputs) or not isinstance(declared.source, str):
        raise RegistryError(f"reader {reader.id!r}: inputs() must return Inputs(source, files)")
    files = [os.path.abspath(f) for f in declared.files]
    if path not in files:
        files.insert(0, path)
    return Inputs(declared.source, tuple(dict.fromkeys(files)))


def option_problems(reader, path, options, environ=None):
    """What is wrong with these options for this reader and input path, as a list of messages (empty: fine).

    Checks unknown names, missing required options (an Option's env variable counts as given) and values outside
    the choices. An empty value counts as not given. Shared by the CLI and the import dialog."""
    environ = os.environ if environ is None else environ
    problems = []
    for name in options:
        if name not in reader.options:
            known = ", ".join(reader.options) or "none"
            problems.append(f"unknown option {name!r} (options: {known})")
    for name, option in reader.options.items():
        value = options.get(name)
        if value is not None and not isinstance(value, str):
            problems.append(f"option {name} must be a string, got {type(value).__name__}")
            continue
        if not value:
            if option.needed(path) and not (option.env and environ.get(option.env)):
                hint = f"one of {', '.join(option.choices)}" if option.choices else option.help
                when = "" if option.required else f" (for {' or '.join(option.required_for)} inputs)"
                problems.append(f"needs option {name}{when}: {hint}")
        elif option.choices and value.lower() not in option.choices:
            problems.append(f"option {name} must be one of {', '.join(option.choices)} (got {value!r})")
    return problems


def check_options(reader, path, options, environ=None):
    """Raise OptionError naming every problem option_problems() finds; return the options that have a value."""
    problems = option_problems(reader, path, options, environ)
    if problems:
        raise OptionError(f"{reader.id}: " + "; ".join(problems))
    return {name: value for name, value in options.items() if value}


def run_reader(reader, path, options):
    """Check the options, then read: the scene dict. Raises OptionError or ReaderError with a one-line message."""
    options = check_options(reader, path, options)
    try:
        return reader.read(path, options)
    except RegistryError:
        raise
    except ValueError as error:
        raise ReaderError(f"{reader.id}: {error}") from error


class Registry:
    def __init__(self):
        self._readers = {}

    def add(self, reader):
        if not isinstance(reader, Reader):
            raise RegistryError("add() takes a Reader")
        if not ID.fullmatch(reader.id) or not reader.id.startswith(reader.title + "."):
            raise RegistryError(f"reader id {reader.id!r} must look like '<title>.<name>' in lower case")
        if reader.id in self._readers:
            raise RegistryError(f"reader {reader.id!r} is already registered")
        if not callable(reader.read):
            raise RegistryError(f"reader {reader.id!r} has no callable read")
        if reader.inputs is not None and not callable(reader.inputs):
            raise RegistryError(f"reader {reader.id!r}: inputs must be callable")
        _check_declaration(reader)
        self._readers[reader.id] = reader

    def remove(self, reader_id):
        self._readers.pop(reader_id, None)

    def get(self, reader_id):
        try:
            return self._readers[reader_id]
        except KeyError:
            known = ", ".join(sorted(self._readers)) or "none"
            raise RegistryError(f"no reader {reader_id!r} (registered: {known})") from None

    def all(self):
        return [self._readers[k] for k in sorted(self._readers)]

    def for_path(self, path):
        return [r for r in self.all() if r.matches(path)]

    def clear(self):
        self._readers.clear()


registry = Registry()


def load_formats(package="spindle.formats", target=None):
    """Import every format package under formats/ and let it register its readers. Returns the loaded names."""
    target = target or registry
    module = importlib.import_module(package)
    loaded = []
    for info in pkgutil.iter_modules(module.__path__):
        if not info.ispkg:
            continue
        sub = importlib.import_module(f"{package}.{info.name}")
        hook = getattr(sub, "register_readers", None)
        if hook:
            hook(target)
            loaded.append(info.name)
    return loaded
