"""Adaptive surface reduction for standalone and session operators."""

from __future__ import annotations

import bpy

from ...integrations.remesh import engine
from .native_bridge import geometry, material_inputs, mesh_data, reduction_weights, texture_inputs


def options(settings, obj, triangle_count):
    vertices = settings.decimation_target_vertices
    faces = settings.decimation_target_faces
    if vertices:
        if vertices < 3:
            raise ValueError("Target Vertices must be at least three")
        target = {"target_vertices": vertices}
    else:
        if not faces:
            # Keep percentage presets compatible without restarting the solver.
            faces = max(4, round(triangle_count * settings.target_percentage ** settings.decimation_passes))
        target = {"target_triangles": faces}
    target.update(reduction_weights(settings, obj))
    return target


def create_candidate(obj, settings, disk=None):
    """Evaluate once and create an independent, modifier-free result in local space."""
    try:
        native = engine()
        evaluated, v, f = geometry(obj)
        params = options(settings, evaluated, len(f))
        uv = None
        materials = None
        if settings.decimation_with_texture:
            uv = texture_inputs(evaluated.data, f)
            params["uv"] = uv
        if len(evaluated.material_slots) > 1:
            materials, params["locked"] = material_inputs(evaluated.data, f)
        result = native.simplify(v, f, **params)
        if settings.decimation_target_vertices and not result["reached"]:
            return None, (f"Topology or UV constraints stopped at {len(result['vertices']):,} vertices. "
                          "Increase Target Vertices or disable Keep Texture."), []
        name = obj.name + settings.output_name_suffix
        data = mesh_data(name, result, evaluated, uv=uv, materials=materials)
        candidate = None
        try:
            candidate = bpy.data.objects.new(name, data)
            candidate.matrix_world = evaluated.matrix_world.copy()
            bpy.context.collection.objects.link(candidate)
        except Exception:
            if candidate is not None:
                bpy.data.objects.remove(candidate, do_unlink=True)
            bpy.data.meshes.remove(data)
            raise
    except (ValueError, RuntimeError, OSError, MemoryError) as exc:
        return None, str(exc) or "Insufficient memory for reduction", []
    return candidate, "", [{
        "pass": 1, "success": True, "reached": result["reached"],
        "input_faces": len(f), "output_faces": len(data.polygons),
        "input_vertices": len(v), "output_vertices": len(data.vertices),
    }]


class DecimationService:
    def decimate(self, candidate, settings, *, disk=None):
        return create_candidate(candidate, settings, disk=disk)
