"""The reader registry: how formats/<title>/ plug into the core.

A format package registers readers from its register_readers(registry) function:

    from ..core.registry import Reader

    def read_level(path, options):
        ...                                   # parse the player's own file
        return scene                          # a dict in the neutral schema (core/schema.py)

    def register_readers(registry):
        registry.add(Reader(id="kz3.level", title="kz3", label="KZ3 level",
                            extensions=(".core",), read=read_level,
                            description="..."))

Reader ids are "<title>.<name>", unique across all formats. read(path, options) gets the input path and a dict of
string options from the command line or the UI, and returns a scene dict; the core validates it before building.
Readers must not write into the input folder and must not hold or need decryption keys.
"""
import importlib
import pkgutil
import re
from dataclasses import dataclass, field
from typing import Callable

ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class Reader:
    id: str
    title: str
    label: str
    read: Callable
    extensions: tuple = ()
    description: str = ""
    options: dict = field(default_factory=dict)  # option name -> help text, shown by the CLI

    def matches(self, path):
        return not self.extensions or str(path).lower().endswith(tuple(e.lower() for e in self.extensions))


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
