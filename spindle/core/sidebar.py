"""A 3D View sidebar for Spindle scenes (the sidebar shell adapted from rc-blender's scene tools).

View3D > Sidebar > Spindle lists the scenes that have a camera ("clips") and the armatures in the current scene,
with one button per bone collection (see rig.py). Two operators back it:
- spindle.change_scene(target): open a scene in this window, looking through its camera if it has one;
- spindle.select_controls(target, collection): enter Pose Mode on an armature, selecting only the bones of one
  bone collection (or all bones when collection is empty).
"""
import bpy
from bpy.props import StringProperty

from .rig import select_pose_bone


def _object_mode(context):
    if context.mode == "POSE":
        bpy.ops.object.mode_set(mode="OBJECT")


def _window(context):
    if context.window is not None:
        return context.window
    windows = context.window_manager.windows
    return windows[0] if windows else None


class SPINDLE_OT_change_scene(bpy.types.Operator):
    bl_idname = "spindle.change_scene"
    bl_label = "Open scene"
    bl_description = "Open the selected scene or clip in this window"
    target: StringProperty()

    @classmethod
    def poll(cls, context):
        return context.mode in {"OBJECT", "POSE"}

    def execute(self, context):
        scene = bpy.data.scenes.get(self.target)
        window = _window(context)
        if scene is None or window is None:
            return {"CANCELLED"}
        if context.scene != scene:
            _object_mode(context)
            window.scene = scene
        space = context.space_data if context.area and context.area.type == "VIEW_3D" else None
        if space is not None:
            if scene.camera:
                space.camera = scene.camera
                space.region_3d.view_perspective = "CAMERA"
            elif space.region_3d.view_perspective == "CAMERA":
                space.region_3d.view_perspective = "PERSP"
        return {"FINISHED"}


class SPINDLE_OT_select_controls(bpy.types.Operator):
    bl_idname = "spindle.select_controls"
    bl_label = "Select pose controls"
    bl_description = "Enter Pose Mode on this armature, selecting only the requested bone collection"
    target: StringProperty()
    collection: StringProperty(default="")

    @classmethod
    def poll(cls, context):
        return context.mode in {"OBJECT", "POSE"}

    def execute(self, context):
        rig = context.view_layer.objects.get(self.target)
        if rig is None or rig.type != "ARMATURE" or not rig.visible_get() or rig.hide_select:
            self.report({"WARNING"}, "Show the armature and allow selection first")
            return {"CANCELLED"}
        group = rig.data.collections.get(self.collection) if self.collection else None
        if self.collection and group is None:
            return {"CANCELLED"}
        if group is not None and not group.is_visible_effectively:
            self.report({"WARNING"}, "Show the bone collection first")
            return {"CANCELLED"}
        names = {b.name for b in group.bones} if group else set()
        _object_mode(context)
        for obj in context.selected_objects:
            obj.select_set(False)
        context.view_layer.objects.active = rig
        rig.select_set(True)
        bpy.ops.object.mode_set(mode="POSE")
        if group is not None:
            for bone in rig.pose.bones:
                select_pose_bone(bone, bone.name in names)
            root = next((b for b in group.bones if not b.parent or b.parent.name not in names), None)
            if root is not None:
                rig.data.bones.active = root
        return {"FINISHED"}


class SPINDLE_PT_tools(bpy.types.Panel):
    bl_idname = "SPINDLE_PT_tools"
    bl_label = "Spindle"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Spindle"

    def draw(self, context):
        ui = self.layout
        scene = context.scene
        ui.label(text=scene.name, icon="SCENE_DATA")
        if context.mode not in {"OBJECT", "POSE"}:
            ui.label(text="Leave Edit Mode to switch scenes")
        if scene.camera:
            row = ui.row(align=True)
            row.operator("spindle.change_scene", text="Camera view", icon="CAMERA_DATA").target = scene.name
            row.prop(scene, "frame_current", text="Frame")
        rigs = sorted((o for o in scene.objects if o.type == "ARMATURE"), key=lambda o: o.name)
        for rig in rigs:
            box = ui.box()
            box.label(text=rig.name, icon="ARMATURE_DATA")
            row = box.row(align=True)
            row.operator("spindle.select_controls", text="Pose").target = rig.name
            for collection in rig.data.collections:
                op = row.operator("spindle.select_controls", text=collection.name)
                op.target, op.collection = rig.name, collection.name
            if context.active_object == rig:
                box.prop(rig, "show_in_front", text="In front")
        clips = [s for s in bpy.data.scenes if s.camera]
        if clips:
            ui.separator()
            ui.label(text="Scenes with cameras")
            for clip in clips:
                ui.operator("spindle.change_scene", text=clip.name, icon="CAMERA_DATA",
                            depress=clip == scene).target = clip.name
        others = [s for s in bpy.data.scenes if not s.camera and s != scene]
        for other in others:
            ui.operator("spindle.change_scene", text=other.name, icon="WORLD").target = other.name


CLASSES = (SPINDLE_OT_change_scene, SPINDLE_OT_select_controls, SPINDLE_PT_tools)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
