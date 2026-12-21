"""Ratchet & Clank readers (ten profiles). See docs/formats-rc.md.

Adapted from rc-blender (commit 7854bda) by the same author. Readers return the neutral scene; nothing here imports bpy.
"""
import struct

from ...core.registry import Option, Reader

HD = ("rc1", "rc2", "rc3", "dlhd")
LATER = ("tods", "qfb", "acit", "a4o", "ffa", "nexus")
PROFILES = HD + LATER

TEXTURE_DIR = Option("folder for decoded DDS/PNG textures (default: a new temporary folder); not the input's folder, "
                     "inside it or above it", kind="folder", label="Texture folder")
DEBUG_DAT = Option("tods: the level's DEBUG.DAT from your own copy, for source names (optional)", kind="file",
                   label="Level DEBUG.DAT")
GAME_DEBUG_DAT = Option("tods: BUILT/GAME/DEBUG.DAT from your own copy, for gameplay class names (optional)",
                        kind="file", label="Game DEBUG.DAT")


def _profile(allowed):
    return Option("game profile: " + ", ".join(allowed), required=True, choices=allowed, label="Game")


def _game(options, allowed):
    game = (options.get("game") or "").lower()
    if game not in allowed:
        raise ValueError(f"option game must be one of {', '.join(allowed)} (got {game or 'nothing'})")
    return {**options, "game": game}


# What a malformed source can raise below the readers: a read past the end (struct.error), an index or a lookup
# outside a table (IndexError, KeyError). The readers and their per-model skips report these as ValueError.
MALFORMED = (struct.error, IndexError, KeyError)


def _guard(read):
    """Report a read past the end of a malformed or truncated source, or a lookup outside a table, as a ValueError."""
    def wrapped(path, options):
        try:
            return read(path, options)
        except MALFORMED as error:
            raise ValueError(f"truncated or malformed source: {type(error).__name__} {error}") from None
    return wrapped


@_guard
def read_level(path, options):
    options = _game(options, PROFILES)
    if options["game"] in HD:
        from .hd import hd_level
        return hd_level(path, options)
    from .ighw import later_level
    return later_level(path, options)


@_guard
def read_actor(path, options):
    options = _game(options, LATER)
    from .actors import later_actors
    return later_actors(path, options)


@_guard
def read_hd_actor(path, options):
    options = _game(options, HD)
    from .hd_actors import hd_actors
    return hd_actors(path, options)


@_guard
def read_collision(path, options):
    options = _game(options, ("tods",))
    from .tod_collision import collision
    return collision(path, options)


def register_readers(registry):
    registry.add(Reader(
        id="rc.level", title="rc", label="R&C level", extensions=(".psarc", ".ps3"), read=read_level,
        description="Terrain, Ties, Shrubs, materials and textures of one level, any of the ten profiles "
                    "(tods also Foliage, lightmaps and gameplay Moby placements)",
        options={"game": _profile(PROFILES),
                 "level": Option("HD profiles: level number (default: the lowest in the source)"),
                 "debug_dat": DEBUG_DAT,
                 "game_debug_dat": GAME_DEBUG_DAT,
                 "texture_dir": TEXTURE_DIR}))
    registry.add(Reader(
        id="rc.actor", title="rc", label="R&C actor models (later games)", extensions=(".psarc",), read=read_actor,
        description="Skinned Moby models and skeletons from a later-game level cache (cinematic actors by default)",
        options={"game": _profile(LATER),
                 "actors": Option("cinematic (default: the actors the level's cinematics use) or all",
                                  default="cinematic", choices=("cinematic", "all")),
                 "id": Option("one model: its uid (0x... for the asset-lookup profiles) or row index (tods, qfb)"),
                 "animations": Option("tods: on (default) or off: the Mobys' inline animations",
                                      choices=("on", "off")),
                 "debug_dat": DEBUG_DAT,
                 "texture_dir": TEXTURE_DIR}))
    registry.add(Reader(
        id="rc.hd_actor", title="rc", label="R&C HD Moby models", extensions=(".psarc", ".ps3"), read=read_hd_actor,
        description="Moby models and skeletons resident in an HD level's engine or in one of its Moby packs",
        options={"game": _profile(HD),
                 "level": Option("level number (default: the lowest in the source)"),
                 "pack": Option("engine (default), mobyloadN or gameplay_mission_classes[N]", default="engine"),
                 "id": Option("one model by its id"), "texture_dir": TEXTURE_DIR}))
    registry.add(Reader(
        id="rc.collision", title="rc", label="R&C level collision (Tools of Destruction)",
        extensions=(".psarc", ".dat"), read=read_collision,
        description="Collision meshes and their placements from a Tools of Destruction level's collision.dat",
        options={"game": _profile(("tods",)),
                 "game_debug_dat": Option("BUILT/GAME/DEBUG.DAT from your own copy, for kMaterialID names "
                                          "(optional)", kind="file", label="Game DEBUG.DAT")}))
