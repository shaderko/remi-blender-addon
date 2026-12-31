"""Voxel and guided-volume remesh service."""

from __future__ import annotations

import bpy

from ...blender.mesh_objects import (
    apply_modifiers,
    duplicate_object,
    remove_mesh_object,
)
from . import geometry_nodes
from ..repair.service import (
    _closing_volume_remesh,
    _detail_recovery_distance,
    _guided_hole_patches,
    _hole_close_distance,
    _prepare_hole_repair,
)


def create_candidate(
    source,
    settings,
    suffix="_remesh",
    apply_result=False,
    candidate=None,
    disk=None,
):
    """Build a remesh result without changing ``source``."""
    if settings.remesh_backend == "VOLUME":
        result, error, report = _closing_volume_remesh(
            source,
            settings,
            suffix,
            result=candidate,
        )
        if not error:
            report["backend"] = "VOLUME"
        return result, error, report

    report = {"backend": settings.remesh_backend, "voxel_size": settings.voxel_size,
              "surface_offset_voxels": settings.voxel_surface_offset}
    if settings.use_hole_repair and settings.hole_repair_method in {"ALPHA_WRAP", "VOLUME"}:
        result, error, patch_report = _guided_hole_patches(
            source,
            settings,
            suffix,
            prepared=candidate,
            disk=disk,
        )
        if error:
            return None, error, patch_report
        report.update(patch_report)
    else:
        result = candidate or duplicate_object(source, suffix)
    try:
        result.select_set(True)
        bpy.context.view_layer.objects.active = result
        _prepare_hole_repair(result, settings)
        if settings.remesh_backend == "NATIVE":
            from .native_bridge import rebuild
            if settings.use_hole_repair and settings.hole_repair_method == "HYBRID":
                raise ValueError("For hybrid closing, run Repair first or choose Blender SDF")
            report.update(rebuild(result, settings))
            return result, "", report
        geometry_nodes.apply_remi_modifier(
            obj=result,
            voxel_size=settings.voxel_size,
            surface_offset_voxels=settings.voxel_surface_offset,
            hole_close_distance=_hole_close_distance(result, settings),
            detail_recovery_distance=_detail_recovery_distance(result, settings),
            fillet_radius=settings.fillet_radius if settings.use_sdf_fillet else 0.0,
            smooth_iterations=(
                settings.smoothing_iterations if settings.use_sdf_smoothing else 0
            ),
        )
        if apply_result:
            apply_modifiers(result)
    except (RuntimeError, ValueError, MemoryError) as exc:
        remove_mesh_object(result)
        return None, str(exc) or "Insufficient memory for remeshing", {}
    except Exception:
        remove_mesh_object(result)
        raise
    return result, "", report


class RemeshService:
    """Coordinate remeshing and optional face reduction for one feature."""

    def __init__(self, decimation):
        self._decimation = decimation

    def remesh(self, source, settings, *, candidate=None, disk=None):
        return create_candidate(
            source,
            settings,
            apply_result=True,
            candidate=candidate,
            disk=disk,
        )

    def decimate(self, candidate, settings, *, disk=None):
        return self._decimation.decimate(candidate, settings, disk=disk)
