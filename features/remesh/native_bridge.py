"""Bulk array exchange between evaluated Blender meshes and remi-remesh."""

import bpy
import numpy as np

from ...integrations.remesh import engine


def geometry(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return evaluated, *geometry_arrays(evaluated.data)


def geometry_arrays(mesh):
    mesh.calc_loop_triangles()
    v = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    f = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.vertices.foreach_get("co", v.ravel())
    mesh.loop_triangles.foreach_get("vertices", f.ravel())
    return v, f


def transfer_colors(source, mesh, result):
    """Keep point colors and the surviving face corners for color-driven shaders."""
    for attr in source.color_attributes:
        if attr.domain == "POINT":
            indices = result["source_vertices"]
        elif attr.domain == "CORNER":
            loops = np.empty((len(source.loop_triangles), 3), dtype=np.int32)
            source.loop_triangles.foreach_get("loops", loops.ravel())
            if "source_corners" in result:
                indices = loops.ravel()[result["source_corners"]]
            else:
                indices = loops[result["source_triangles"]]
        else:
            continue
        colors = np.empty((len(attr.data), 4), dtype=np.float32)
        attr.data.foreach_get("color", colors.ravel())
        layer = mesh.color_attributes.new(name=attr.name, type=attr.data_type, domain=attr.domain)
        layer.data.foreach_set("color", colors[indices].ravel())
    if source.color_attributes.active_color:
        mesh.color_attributes.active_color_index = source.color_attributes.active_color_index
        mesh.color_attributes.render_color_index = source.color_attributes.render_color_index


def mesh_data(name, result, evaluated, *, uv=None, materials=None):
    """Build the entire result before touching a session-owned object."""
    mesh = bpy.data.meshes.new(name)
    try:
        v = result["vertices"]
        f = result["triangles"]
        mesh.vertices.add(len(v))
        mesh.vertices.foreach_set("co", np.asarray(v, dtype=np.float32).ravel())
        mesh.loops.add(f.size)
        mesh.loops.foreach_set("vertex_index", f.astype(np.int32).ravel())
        mesh.polygons.add(len(f))
        mesh.polygons.foreach_set("loop_start", np.arange(0, f.size, 3, dtype=np.int32))
        mesh.update(calc_edges=True)
        for slot in evaluated.material_slots:
            mesh.materials.append(slot.material.original if slot.material else None)
        if materials is not None:
            mesh.polygons.foreach_set("material_index", materials[result["source_triangles"]])
        if uv is not None:
            original = evaluated.data.uv_layers
            for source, channel in zip(original, uv, strict=True):
                layer = mesh.uv_layers.new(name=source.name, do_init=False)
                values = channel.reshape(-1, 2)[result["source_corners"]]
                layer.data.foreach_set("uv", values.ravel())
            mesh.uv_layers.active_index = original.active_index
            for source, layer in zip(original, mesh.uv_layers):
                if source.active_render:
                    layer.active_render = True
                if source.active_clone:
                    layer.active_clone = True
        if "source_triangles" in result:
            transfer_colors(evaluated.data, mesh, result)
            smooth = np.empty(len(evaluated.data.loop_triangles), dtype=np.bool_)
            evaluated.data.loop_triangles.foreach_get("use_smooth", smooth)
            mesh.polygons.foreach_set("use_smooth", smooth[result["source_triangles"]])
        return mesh
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise


def rebuild(obj, settings):
    evaluated, v, f = geometry(obj)
    result = engine().remesh(v, f, voxel_size=settings.voxel_size, offset=settings.voxel_surface_offset)
    data = mesh_data(obj.data.name, result, evaluated)
    previous = obj.data
    obj.modifiers.clear()
    obj.data = data
    if not previous.users:
        bpy.data.meshes.remove(previous)
    return {"vertices": len(data.vertices), "faces": len(data.polygons)}


def texture_inputs(mesh, f):
    if not mesh.uv_layers:
        raise ValueError("Keep Texture needs a mesh with UVs")
    indices = np.empty_like(f)
    mesh.loop_triangles.foreach_get("loops", indices.ravel())
    values = np.empty((len(mesh.uv_layers), len(f), 3, 2), dtype=np.float32)
    uv = np.empty((len(mesh.loops), 2), dtype=np.float32)
    for channel, layer in zip(values, mesh.uv_layers):
        layer.data.foreach_get("uv", uv.ravel())
        channel[:] = uv[indices]
    return values


def reduction_weights(settings, obj):
    weights = {"detail": settings.decimation_detail if settings.decimation_preserve_detail else 0}
    if settings.decimation_distance_power:
        camera = bpy.context.scene.camera
        if camera is None:
            raise ValueError("Camera weighting needs an active scene camera")
        eye = obj.matrix_world.inverted() @ camera.matrix_world.translation
        weights.update(eye=tuple(eye), distance_power=settings.decimation_distance_power)
    return weights


def material_inputs(mesh, f):
    materials = np.empty(len(f), dtype=np.int32)
    mesh.loop_triangles.foreach_get("material_index", materials)
    # A vertex touching multiple material slots must not cross a material border.
    slots = np.empty(len(mesh.vertices), dtype=np.int32)
    slots[f] = materials[:, None]
    locked = np.zeros(len(mesh.vertices), dtype=np.uint8)
    locked[f[slots[f] != materials[:, None]]] = 1
    return materials, locked
