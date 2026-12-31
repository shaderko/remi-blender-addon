"""Compatibility entry point for the native mesh optimization tools."""
import bpy
from bpy.props import EnumProperty
from bpy.types import Operator, PropertyGroup


WORKSPACES = (
    ("OPTIMIZE", "Optimize", "Optimize an existing mesh", "MOD_DECIM", 1),
)


class RemiUIState(PropertyGroup):
    workspace: EnumProperty(items=WORKSPACES, default="OPTIMIZE", options={"SKIP_SAVE"})


def workspace_locked(context):
    session = getattr(context.window_manager, "remi_session", None)
    generation = getattr(context.window_manager, "remi_generation", None)
    images = getattr(context.window_manager, "remi_image", None)
    return bool(
        (session and session.active)
        or (generation and (generation.busy or generation.mesh_busy))
        or (images and images.busy)
    )


def active_workspace(context):
    session = getattr(context.window_manager, "remi_session", None)
    if session and session.active:
        return "OPTIMIZE"
    state = getattr(context.window_manager, "remi_ui", None)
    return state.workspace if state is not None else "OPTIMIZE"


class Remi_OT_SelectWorkspace(Operator):
    bl_idname = "remi.select_workspace"
    bl_label = "Switch Remi Workspace"
    bl_description = "Show mesh optimization tools"

    workspace: EnumProperty(items=WORKSPACES)

    @classmethod
    def poll(cls, context):
        return not workspace_locked(context)

    def execute(self, context):
        context.window_manager.remi_ui.workspace = self.workspace
        if context.screen:
            for area in context.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
        return {"FINISHED"}
