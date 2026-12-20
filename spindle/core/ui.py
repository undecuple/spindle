"""Add-on preferences and menu operators. Registered from the package's register()."""
import json
import os

import bpy
from bpy.props import EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import build, export, registry, schema

ADDON = __package__.rsplit(".", 1)[0]


class SPINDLE_Preferences(bpy.types.AddonPreferences):
    bl_idname = ADDON
    game_folder: StringProperty(name="Game folder", subtype="DIR_PATH",
                                description="Folder holding your own game files; nothing is copied from it")
    export_folder: StringProperty(name="Export folder", subtype="DIR_PATH",
                                  description="Default folder for Godot glTF exports")

    def draw(self, context):
        self.layout.prop(self, "game_folder")
        self.layout.prop(self, "export_folder")


def _reader_items(self, context):
    items = [(r.id, r.label, r.description or r.id) for r in registry.registry.all()]
    return items or [("NONE", "No readers installed", "")]


class SPINDLE_OT_import_scene(bpy.types.Operator, ImportHelper):
    """Import a neutral scene (.json) written by a reader or a test"""
    bl_idname = "spindle.import_scene"
    bl_label = "Import Spindle scene"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def execute(self, context):
        try:
            with open(self.filepath, encoding="utf-8") as stream:
                build.build(json.load(stream), os.path.dirname(self.filepath))
        except (OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class SPINDLE_OT_import_game(bpy.types.Operator, ImportHelper):
    """Import one of your own game files through an installed reader"""
    bl_idname = "spindle.import_game"
    bl_label = "Import game file"
    filter_glob: StringProperty(default="*", options={"HIDDEN"})
    reader: EnumProperty(name="Reader", items=_reader_items)

    def execute(self, context):
        if self.reader == "NONE":
            self.report({"ERROR"}, "No format readers are installed")
            return {"CANCELLED"}
        try:
            scene = schema.validate(registry.registry.get(self.reader).read(self.filepath, {}))
            build.build(scene, os.path.dirname(self.filepath))
        except (OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class SPINDLE_OT_export_godot(bpy.types.Operator, ExportHelper):
    """Export the scene as glTF with the settings tuned for Godot 4.7"""
    bl_idname = "spindle.export_godot"
    bl_label = "Export glTF for Godot"
    filename_ext = ".glb"
    filter_glob: StringProperty(default="*.glb;*.gltf", options={"HIDDEN"})

    def execute(self, context):
        try:
            export.export_gltf(self.filepath)
        except (RuntimeError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


def _import_menu(self, context):
    self.layout.operator(SPINDLE_OT_import_scene.bl_idname, text="Spindle scene (.json)")
    self.layout.operator(SPINDLE_OT_import_game.bl_idname, text="Game file (Spindle readers)")


def _export_menu(self, context):
    self.layout.operator(SPINDLE_OT_export_godot.bl_idname, text="glTF for Godot (.glb)")


CLASSES = (SPINDLE_Preferences, SPINDLE_OT_import_scene, SPINDLE_OT_import_game, SPINDLE_OT_export_godot)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(_import_menu)
    bpy.types.TOPBAR_MT_file_export.append(_export_menu)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(_export_menu)
    bpy.types.TOPBAR_MT_file_import.remove(_import_menu)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
