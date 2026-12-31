"""Remesh and reduction workflow feature."""

from __future__ import annotations

from ..base import FeatureDefaults, session_command, stage_result
from ..contracts import RemeshUseCases
from ...workflow.contracts import (
    FeatureAction,
    FeatureDescriptor,
    FeatureExecutionContext,
    StageResult,
)


class RemeshFeature(FeatureDefaults):
    descriptor = FeatureDescriptor(
        id="REMESH",
        name="Remesh",
        icon="MOD_REMESH",
        next_feature="RETOPOLOGY",
        actions=(
            FeatureAction("REMESH", "Remesh", "Create a clean watertight surface", automatic=True),
            FeatureAction("DECIMATE", "Decimate", "Reduce geometry to one adaptive budget", automatic=True),
        ),
    )

    def __init__(self, service: RemeshUseCases):
        self._service = service

    def scene_settings(self):
        from .settings import SCENE_SETTINGS

        return SCENE_SETTINGS

    def blender_classes(self) -> tuple[type, ...]:
        from .operators import Remi_OT_ApplyRemesh, Remi_OT_Decimate, Remi_OT_SDFRemesh, REMI_OT_create_lods

        return Remi_OT_SDFRemesh, Remi_OT_ApplyRemesh, Remi_OT_Decimate, REMI_OT_create_lods

    def draw(self, layout, context) -> None:
        settings = context.blender_context.scene.remi_settings
        layout.label(text="Remesh", icon="MOD_NORMALEDIT")
        layout.prop(settings, "remesh_backend", text="Method")
        layout.prop(settings, "voxel_size", text="Voxel Size")
        if settings.remesh_backend in {"VOXEL", "NATIVE"}:
            layout.prop(settings, "voxel_surface_offset")
        if settings.remesh_backend == "VOLUME":
            layout.label(text="Closes gaps and fits back to the surface", icon="INFO")
            row = layout.row(align=True)
            row.prop(settings, "hole_close_ratio", text="Crack Size")
            row.prop(settings, "volume_guide_voxel_scale", text="Resolution")
            layout.prop(settings, "volume_surface_fit_ratio", text="Surface Fit Reach")
            layout.prop(settings, "volume_preserve_features", text="Preserve Sharp Creases")
            if settings.volume_preserve_features:
                row = layout.row(align=True)
                row.prop(settings, "volume_feature_angle", text="Feature")
                row.prop(settings, "volume_feature_reach", text="Reach")
        elif settings.remesh_backend == "VOXEL":
            row = layout.row(align=True)
            row.prop(settings, "use_sdf_fillet", text="Fillet")
            row.prop(settings, "use_sdf_smoothing", text="Smooth")
            if settings.use_sdf_fillet:
                layout.prop(settings, "fillet_radius", text="Fillet Radius")
            if settings.use_sdf_smoothing:
                layout.prop(settings, "smoothing_iterations", text="Smooth Steps")

        layout.separator()
        action = layout.column()
        action.scale_y = 1.35
        session_command(action, "REMESH", "Run Remesh", "MOD_NORMALEDIT")

        layout.separator()
        decimate = layout.box()
        decimate.label(text="Adaptive Decimation", icon="MOD_DECIM")
        self.draw_reduction(decimate, settings)
        session_command(decimate, "DECIMATE", "Decimate", "MOD_DECIM")
        lods = layout.box()
        lods.label(text="Adaptive LODs · Original Textures", icon="MOD_DECIM")
        from .lods import draw_settings
        draw_settings(lods, settings)
        lods.operator("remi.create_lods", text="Create LODs from Active Mesh", icon="DUPLICATE")

    def execute(
        self,
        action: FeatureAction,
        context: FeatureExecutionContext,
    ) -> StageResult:
        settings = context.blender_context.scene.remi_settings
        if action.id == "REMESH":
            cached=context.payload.get("cached_remesh_mesh")
            if cached is not None:
                # Internal API: restore a validated mesh through the same session
                # checkpoint transaction. No filesystem path is accepted here.
                import bpy
                if not isinstance(cached,bpy.types.Mesh) or not cached.polygons:
                    raise RuntimeError("Invalid cached remesh geometry")
                previous=context.working_copy.data
                context.working_copy.data=cached.copy()
                if previous.users==0:bpy.data.meshes.remove(previous)
                return stage_result((context.working_copy,"",context.payload.get("cached_remesh_report",{})))
            return stage_result(
                self._service.remesh(
                    context.source,
                    settings,
                    candidate=context.working_copy,
                    disk=context.disk,
                )
            )
        if action.id == "DECIMATE":
            return stage_result(
                self._service.decimate(
                    context.working_copy,
                    settings,
                    disk=context.disk,
                )
            )
        return super().execute(action, context)

    def preflight_automatic(self, action, context):
        settings = context.scene.remi_settings
        if action.id == "DECIMATE" or settings.remesh_backend == "NATIVE":
            from ...integrations.remesh import engine
            engine()
        if action.id == "DECIMATE":
            if 0 < settings.decimation_target_vertices < 3:
                raise RuntimeError("Target Vertices must be at least three")
            if settings.decimation_distance_power and not context.scene.camera:
                raise RuntimeError("Camera weighting needs an active scene camera")
        elif settings.use_hole_repair and settings.hole_repair_method == "ALPHA_WRAP":
            from ...integrations import meshlab
            if not meshlab.ensure_pymeshlab():
                raise RuntimeError(meshlab.pymeshlab_unavailable_message())

    @staticmethod
    def draw_reduction(layout, settings):
        layout.prop(settings, "decimation_target_vertices")
        if not settings.decimation_target_vertices:
            layout.prop(settings, "decimation_target_faces")
            if not settings.decimation_target_faces:
                row = layout.row(align=True)
                row.prop(settings, "decimation_passes", text="Passes")
                row.prop(settings, "target_percentage", text="Keep")
        layout.prop(settings, "decimation_preserve_detail")
        if settings.decimation_preserve_detail:
            layout.prop(settings, "decimation_detail")
        layout.prop(settings, "decimation_distance_power")
        layout.prop(settings, "decimation_with_texture")

    def draw_automatic_settings(self, layout, context, action):
        settings = context.scene.remi_settings
        if action.id == "DECIMATE":
            return self.draw_reduction(layout, settings)
        if settings.remesh_backend == "NATIVE":
            names = ("remesh_backend", "voxel_size", "voxel_surface_offset")
        else:
            names = ("remesh_backend", "voxel_size", "voxel_surface_offset", "use_sdf_fillet", "fillet_radius", "use_sdf_smoothing", "smoothing_iterations")
            if settings.remesh_backend == "VOLUME":
                names = ("remesh_backend", "voxel_size", "hole_close_ratio", "volume_guide_voxel_scale", "volume_surface_fit_ratio", "volume_preserve_features", "volume_feature_angle", "volume_feature_reach")
        for name in names:
            layout.prop(settings, name)
