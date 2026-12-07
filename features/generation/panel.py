"""Focused generation controls with runtime details kept in a popover."""
from pathlib import Path

import bpy

from ...integrations.splat_mesh.settings import MESH_FIELDS
from ...blender.reconstructed_mesh import is_reconstructed_mesh, mesh_for_splat
from .mesh_operators import can_convert, splat_source


def _draw_status(layout, state):
    if not state.status:
        return
    row = layout.row(align=True)
    if state.busy:
        row.label(text=state.status, icon="TIME")
        row.operator("remi.cancel_generation", text="Stop Waiting" if state.status.startswith("API") else "", icon="CANCEL")
    elif state.status_kind == "SUCCESS":
        row.label(text="Models ready" if state.status.startswith("Models downloaded") else "Model ready", icon="CHECKMARK")
    elif state.status_kind == "CANCELLED":
        row.label(text="Cancelled")
    elif state.status_kind == "ERROR":
        row.label(text=state.status, icon="ERROR")
    if not state.busy and state.directory:
        row.operator("wm.path_open", text="", icon="FILE_FOLDER").filepath = state.directory


def draw_generation(layout, context):
    settings = context.scene.remi_generation
    state = context.window_manager.remi_generation
    heading = layout.row(align=True)
    heading.label(text="Image")
    heading.popover(panel="Remi_PT_GenerationSettings", text="", icon="PREFERENCES")
    controls = layout.column()
    controls.enabled = not state.busy and not state.mesh_busy and context.mode == "OBJECT"
    controls.prop(settings, "image", text="")
    controls.separator()
    actions = controls.row(align=True)
    actions.scale_y = 1.6
    primary = actions.row(align=True)
    primary.enabled = bool(settings.image.strip())
    primary.operator("remi.generate_splats", text="Generate", icon="PLAY")
    actions.operator("remi.import_splats", text="", icon="IMPORT")
    if context.mode != "OBJECT":
        layout.label(text="Switch to Object Mode to generate", icon="INFO")
    _draw_status(layout, state)
    draw_mesh_controls(layout, context, state)


def draw_mesh_controls(layout, context, state):
    if state.mesh_busy:
        row = layout.row(align=True)
        row.label(text=state.mesh_status or "Creating mesh…", icon="TIME")
        row.operator("remi.cancel_mesh", text="", icon="CANCEL")
        return
    active = context.view_layer.objects.active
    source = splat_source(context)
    mesh = mesh_for_splat(source) if source else (active if is_reconstructed_mesh(active) else None)
    if mesh is not None:
        row = layout.row(align=True)
        row.label(text=f"Mesh ready · {len(mesh.data.polygons):,} triangles", icon="CHECKMARK")
        mesh_path = mesh.get("remi_mesh_ply")
        if mesh_path:
            row.operator("wm.path_open", text="", icon="FILE_FOLDER").filepath = str(Path(mesh_path).parent)
        row.operator("remi.select_workspace", text="Optimize", icon="MOD_DECIM").workspace = "OPTIMIZE"
        row.operator("remi.select_workspace", text="Texture", icon="TEXTURE").workspace = "TEXTURE"
    current = source.name if source is not None else (active.name if active is not None else "")
    if state.mesh_source_object == current:
        if state.mesh_status_kind == "ERROR" and state.mesh_status:
            layout.label(text=state.mesh_status, icon="ERROR")
        elif state.mesh_status_kind == "CANCELLED" and state.mesh_status:
            layout.label(text=state.mesh_status)
        elif state.mesh_status_kind == "SUCCESS" and state.mesh_status == "Surface tool ready":
            layout.label(text=state.mesh_status, icon="CHECKMARK")
    if can_convert(context):
        row = layout.row()
        row.scale_y = 1.35
        row.operator("remi.create_mesh", text="Recreate Mesh" if mesh else "Create Mesh", icon="MOD_REMESH")


def draw_generation_settings(layout, context, include_backend=True):
    layout.use_property_split = True
    layout.use_property_decorate = False
    controls = layout.column()
    controls.enabled = not (
        context.window_manager.remi_generation.busy
        or context.window_manager.remi_generation.mesh_busy
    )
    settings = context.scene.remi_generation
    from ..cloud.generation import draw_backend, is_api
    controls.label(text="3D Generation", icon="OUTLINER_OB_POINTCLOUD")
    controls.prop(settings, "engine")
    if is_api(context, "generate"):
        from ...integrations.remi_cloud.client import runtime
        model = runtime.status().get("capabilities", {}).get("modelGeneration", {}).get("model")
        controls.label(text=f"Cloud model: {model or 'Connect to discover'}", icon="INFO")
    controls.prop(settings, "gaussians")
    controls.prop(settings, "seed")
    if settings.model == "idol" and not is_api(context, "generate"):
        controls.prop(settings, "idol_steps")
    if settings.model == "triposplat":
        controls.prop(settings, "triposplat_steps")
        controls.prop(settings, "triposplat_guidance")
        controls.prop(settings, "triposplat_shift")
    controls.separator()
    if not is_api(context, "generate"):
        controls.prop(settings, "python")
        controls.prop(settings, "models")
        if settings.model != "idol":
            controls.prop(settings, "download_url")
        controls.operator("remi.download_models", text="Download Models", icon="IMPORT")
        controls.prop(settings, "model_cache_minutes", text="Keep Model Loaded (min)")
        if settings.model_cache_minutes:
            controls.label(text=f"Warm cache for {settings.model_cache_minutes} min", icon="TIME")
    controls.prop(settings, "output")
    controls.separator()
    controls.label(text="Reconstructed Mesh")
    for name in MESH_FIELDS:
        controls.prop(settings, f"mesh_{name}")
    controls.label(text="Native Gaussian rendering · Blender 5.3+", icon="INFO")
    controls.label(text="Uses the bundled Rust CPU mesher", icon="INFO")
    controls.prop(settings, "mesh_output")


class Remi_PT_GenerationSettings(bpy.types.Panel):
    bl_label = "Generation Settings"
    bl_idname = "Remi_PT_GenerationSettings"
    bl_space_type = "VIEW_3D"
    bl_region_type = "HEADER"
    bl_ui_units_x = 20

    def draw(self, context):
        draw_generation_settings(self.layout, context)