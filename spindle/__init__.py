"""Spindle: a Blender add-on that reads your own console game data through per-title readers
and exports Godot-ready glTF. See README.md."""

bl_info = {
    "name": "Spindle",
    "author": "Spindle contributors",
    "version": (0, 1, 1),
    "blender": (4, 2, 0),
    "location": "File > Import / Export",
    "description": "Import your own console game data through per-title readers and export glTF for Godot",
    "category": "Import-Export",
}


def register():
    from .core import registry, sidebar, ui
    ui.register()
    sidebar.register()
    registry.load_formats(__name__ + ".formats")


def unregister():
    from .core import registry, sidebar, ui
    registry.registry.clear()
    sidebar.unregister()
    ui.unregister()
