"""Add-on preferences and menu operators. Registered from the package's register()."""
import json
import os
import textwrap

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, StringProperty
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


def _declared(item):
    """The Option a dialog row stands for, or None (a reader that is no longer installed)."""
    try:
        return registry.registry.get(item.reader).options.get(item.name)
    except registry.RegistryError:
        return None


_CHOICES = {}  # (reader, option) -> enum items; Blender needs the strings of dynamic enum items kept alive


def _choice_items(self, context):
    option = _declared(self)
    key = (self.reader, self.name)
    if key not in _CHOICES:
        choices = option.choices if option else ()
        unset = "Choose one" if option and option.required else \
            (f"Default ({option.default})" if option and option.default else "Default")
        _CHOICES[key] = [("NONE", unset, "Not set")] + [(c, c, c) for c in choices]
        _CHOICES[key] = [(ident, name, desc, number) for number, (ident, name, desc) in enumerate(_CHOICES[key])]
    return _CHOICES[key]


def _choice_get(self):
    option = _declared(self)
    value = self.value.lower()
    return option.choices.index(value) + 1 if option and value in option.choices else 0


def _choice_set(self, number):
    option = _declared(self)
    self.value = option.choices[number - 1] if option and 0 < number <= len(option.choices) else ""


def _value_get(self):
    return self.value


def _value_set(self, value):
    self.value = value


class SPINDLE_PG_option(bpy.types.PropertyGroup):
    """One option a script passes: options=[{"name": "game", "value": "rc1"}], like --option game=rc1."""
    value: StringProperty(name="Value")


class SPINDLE_PG_option_row(bpy.types.PropertyGroup):
    """One row of the import dialog: reader and name say which option it is; value is what the reader gets. choice,
    file and folder are views of value for options with choices, file paths and folder paths. The dialog draws a
    path as plain text (value) with a button that takes the browser's selection, because a path field's own browse
    button cannot open a second file browser inside the import one; file and folder stay for scripts."""
    reader: StringProperty(name="Reader")
    value: StringProperty(name="Value", description="The option's value, as --option NAME=VALUE gives it")
    choice: EnumProperty(name="Value", items=_choice_items, get=_choice_get, set=_choice_set)
    file: StringProperty(name="Value", subtype="FILE_PATH", get=_value_get, set=_value_set)
    folder: StringProperty(name="Value", subtype="DIR_PATH", get=_value_get, set=_value_set)


def sync_options(props):
    """Give the dialog one row per option of every installed reader, keeping the values already there (Blender
    remembers them from the last import)."""
    have = {(row.reader, row.name) for row in props.rows}
    for reader in registry.registry.all():
        for name in reader.options:
            if (reader.id, name) not in have:
                row = props.rows.add()
                row.reader, row.name = reader.id, name


def option_values(props, reader):
    """The options this import gives the reader: in the dialog, the reader's own rows that have a value; then any
    options a script passed, which win. The shared check validates the result like --option on the command line."""
    values = {}
    if props.from_dialog:
        for row in props.rows:
            option = reader.options.get(row.name) if row.reader == reader.id else None
            if option is not None and row.value:
                values[row.name] = bpy.path.abspath(row.value) if option.kind in ("file", "folder") else row.value
    for item in props.options:
        if item.value:
            values[item.name] = item.value
    return values


def dialog_problems(props):
    """What stops the import, in the words the dialog shows: the shared option check for the selected reader."""
    if props.reader == "NONE":
        return ["No format readers are installed"]
    reader = registry.registry.get(props.reader)
    return registry.option_problems(reader, props.filepath, option_values(props, reader))


# Wrapping text to the panel: a character of Blender's interface font is at most about CHAR pixels wide at a UI
# scale of 1; MARGIN is the panel's padding, ICON the room an icon takes in front of a line, BOX a box's own border.
CHAR, MARGIN, ICON, BOX = 7, 24, 22, 12


def wrap_chars(context, indent=0):
    """How many characters fit on one line of the region being drawn (the file browser's side panel), from its
    width in pixels and the interface scale, so that Blender does not cut wrapped text off with an ellipsis.
    Without a region (a script or a test drawing without a window) it is 48. Never fewer than 16."""
    width = getattr(getattr(context, "region", None), "width", 0)
    if not width:
        return 48
    system = getattr(getattr(context, "preferences", None), "system", None)
    scale = getattr(system, "ui_scale", 0) or 1.0
    return max(16, int((width - (MARGIN + indent) * scale) // (CHAR * scale)))


def browser_path(kind, directory, filename):
    """The path the file browser's selection gives a file or folder option: for a file, the directory plus the
    selected file; for a folder, the selected entry if it is a folder, else the open directory. None when nothing
    fits (a file option without an existing file selected)."""
    if isinstance(directory, bytes):
        directory = os.fsdecode(directory)
    selected = os.path.join(directory, filename) if directory and filename else ""
    if kind == "file":
        return selected if selected and os.path.isfile(selected) else None
    if selected and os.path.isdir(selected):
        return selected
    return directory or None


class SPINDLE_OT_import_option_from_browser(bpy.types.Operator):
    """Use the path selected in the file browser for this option"""
    bl_idname = "spindle.import_option_from_browser"
    bl_label = "Use selection"
    bl_options = {"INTERNAL"}
    reader: StringProperty(name="Reader", options={"HIDDEN", "SKIP_SAVE"})
    option: StringProperty(name="Option", options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        try:
            kind = registry.registry.get(properties.reader).options[properties.option].kind
        except (registry.RegistryError, KeyError):
            kind = "file"
        return "Use the file selected in the browser" if kind == "file" else \
            "Use the folder selected in the browser, or the one open in it"

    @staticmethod
    def _import_operator(context):
        """The running import operator, through the file browser it opened (its side panel draws this button)."""
        space = getattr(context, "space_data", None)
        if getattr(space, "type", "") != "FILE_BROWSER":
            return None, None
        op = space.active_operator
        return (op, space.params) if op is not None and hasattr(op, "rows") else (None, None)

    @classmethod
    def poll(cls, context):
        return cls._import_operator(context)[0] is not None

    def execute(self, context):
        op, params = self._import_operator(context)
        if op is None:
            self.report({"ERROR"}, "Only works in the Game file import browser")
            return {"CANCELLED"}
        try:
            kind = registry.registry.get(self.reader).options[self.option].kind
        except (registry.RegistryError, KeyError):
            self.report({"ERROR"}, f"{self.reader} has no option {self.option}")
            return {"CANCELLED"}
        # The entry last clicked in the list (Blender gives the file browser's regions active_file); clicking a
        # folder does not change params.filename, which keeps the last file clicked or typed.
        active = getattr(context, "active_file", None)
        path = browser_path(kind, params.directory, active.relative_path if active is not None else params.filename)
        if path is None:
            self.report({"WARNING"}, "Select a file in the browser first")
            return {"CANCELLED"}
        for row in op.rows:
            if row.reader == self.reader and row.name == self.option:
                row.value = path
                break
        if context.area is not None:
            context.area.tag_redraw()
        return {"FINISHED"}


class SPINDLE_OT_import_game(bpy.types.Operator, ImportHelper):
    """Import one of your own game files through an installed reader"""
    bl_idname = "spindle.import_game"
    bl_label = "Import game file"
    filter_glob: StringProperty(default="*", options={"HIDDEN"})
    reader: EnumProperty(name="Reader", items=_reader_items)
    options: CollectionProperty(type=SPINDLE_PG_option, name="Reader options", options={"HIDDEN", "SKIP_SAVE"},
                                description="Options for the reader, as name and value (for scripts)")
    rows: CollectionProperty(type=SPINDLE_PG_option_row, options={"HIDDEN"})
    from_dialog: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})
    show_help: BoolProperty(name="Explain the options", default=False)

    def invoke(self, context, event):
        sync_options(self)
        self.from_dialog = True
        return ImportHelper.invoke(self, context, event)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "reader")
        if self.reader == "NONE":
            return
        reader = registry.registry.get(self.reader)
        rows = {(row.reader, row.name): row for row in self.rows}
        help_chars = wrap_chars(context, ICON)
        column = layout.column(align=True)
        for name, option in reader.options.items():
            row = rows.get((reader.id, name))
            if row is None:
                continue
            # The label on its own line: the side panel is too narrow for a label and a field side by side.
            label = option.label or name.replace("_", " ").capitalize()
            if option.needed(self.filepath):
                label += " (required)"
            column.label(text=label)
            if option.choices:
                column.prop(row, "choice", text="")
            elif option.kind in ("file", "folder"):
                line = column.row(align=True)
                line.prop(row, "value", text="")
                pick = line.operator(SPINDLE_OT_import_option_from_browser.bl_idname, text="",
                                     icon="FILE" if option.kind == "file" else "FILE_FOLDER")
                pick.reader, pick.option = reader.id, name
            else:
                column.prop(row, "value", text="")
            if self.show_help and option.help:
                for line in textwrap.wrap(option.help, help_chars):
                    column.label(text=line, icon="BLANK1")
        layout.prop(self, "show_help")
        for problem in dialog_problems(self):
            box = layout.box()
            box.alert = True
            for n, line in enumerate(textwrap.wrap(problem, wrap_chars(context, ICON + BOX))):
                box.label(text=line, icon="ERROR" if n == 0 else "BLANK1")

    def execute(self, context):
        if self.reader == "NONE":
            self.report({"ERROR"}, "No format readers are installed")
            return {"CANCELLED"}
        try:
            reader = registry.registry.get(self.reader)
            scene = schema.validate(registry.run_reader(reader, self.filepath, option_values(self, reader)))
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


CLASSES = (SPINDLE_Preferences, SPINDLE_PG_option, SPINDLE_PG_option_row, SPINDLE_OT_import_scene,
           SPINDLE_OT_import_option_from_browser, SPINDLE_OT_import_game, SPINDLE_OT_export_godot)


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
