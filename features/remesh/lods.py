"""Generate scene LODs from one native solve per source, sharing the original maps."""

from collections import defaultdict
import math

import bpy
import numpy as np

from ...integrations.remesh import engine
from .native_bridge import geometry_arrays, material_inputs, mesh_data, reduction_weights, texture_inputs


def draw_settings(layout, settings):
    for name in ("lod_levels", "lod_ratio"):
        layout.prop(settings, name)
    layout.prop(settings, "decimation_preserve_detail")
    if settings.decimation_preserve_detail:
        layout.prop(settings, "decimation_detail")
    layout.prop(settings, "decimation_distance_power")
    layout.label(text="Remi adaptive reduction · all UV maps preserved", icon="MOD_DECIM")
    layout.label(text="Original materials and textures are shared", icon="IMAGE_DATA")
    layout.label(text="Source is LOD0; reduced copies start hidden")


def _snapshot():
    return {key: set(getattr(bpy.data, key)) for key in ("objects", "meshes", "collections")}


def _discard_new(before):
    created = [item for key, values in before.items() for item in set(getattr(bpy.data, key))-values]
    if created:
        bpy.data.batch_remove(ids=created)


def _evaluated_copy(context, source):
    """Snapshot evaluated geometry once so subsequent scene edits cannot invalidate it."""
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = source.evaluated_get(depsgraph)
    mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
    for index, slot in enumerate(evaluated.material_slots):
        mesh.materials[index] = slot.material.original if slot.material else None
    obj = bpy.data.objects.new(source.name + " · LOD work", mesh)
    obj.matrix_world = evaluated.matrix_world.copy()
    return obj


def _edge_keys(edges):
    """Undirected pairs of original vertex indices."""
    return (np.minimum(edges[:, 0], edges[:, 1]).astype(np.int64) << 32) | np.maximum(edges[:, 0], edges[:, 1])


def _marked_edges(mesh, locked):
    """Protect explicitly marked seams and sharp edges even on untextured models."""
    markers = {}
    endpoints = None
    for name in ("use_seam", "use_edge_sharp"):
        flags = np.empty(len(mesh.edges), dtype=np.bool_)
        mesh.edges.foreach_get(name, flags)
        if not flags.any():
            continue
        if endpoints is None:
            endpoints = np.empty((len(mesh.edges), 2), dtype=np.int32)
            mesh.edges.foreach_get("vertices", endpoints.ravel())
        pairs = endpoints[flags]
        locked[pairs] = 1
        markers[name] = _edge_keys(pairs)
    return markers


def _restore_groups(source, base, obj, ids):
    if not source.vertex_groups:
        return
    for group in source.vertex_groups:
        obj.vertex_groups.new(name=group.name).lock_weight = group.lock_weight
    weights = defaultdict(list)
    for index, src in enumerate(ids):
        for weight in base.data.vertices[int(src)].groups:
            if weight.group < len(obj.vertex_groups):
                weights[weight.group, weight.weight].append(index)
    for (group, value), indices in weights.items():
        obj.vertex_groups[group].add(indices, value, "REPLACE")


def _reduce(context, source, collection, levels, ratio):
    base = _evaluated_copy(context, source)
    mesh = base.data
    try:
        v, f = geometry_arrays(mesh)
        targets = [max(1, int(len(f) * ratio**i)) for i in range(1, levels+1)]
        uv = texture_inputs(mesh, f) if mesh.uv_layers else None
        materials, locked = material_inputs(mesh, f)
        markers = _marked_edges(mesh, locked)
        results = engine().lods(v, f, targets=targets, uv=uv, locked=locked, lock_boundaries=True,
                                **reduction_weights(context.scene.remi_settings, base))
        objects = []
        for level, result in enumerate(results, 1):
            name = f"{source.name}_LOD{level}"
            data = mesh_data(name, result, base, uv=uv, materials=materials)
            obj = bpy.data.objects.new(name, data)
            collection.objects.link(obj)
            obj.matrix_world = base.matrix_world.copy()
            ids = result["source_vertices"]
            if markers:
                edges = np.empty((len(data.edges), 2), dtype=np.int32)
                data.edges.foreach_get("vertices", edges.ravel())
                keys = _edge_keys(ids[edges])
                for name, marked in markers.items():
                    data.edges.foreach_set(name, np.isin(keys, marked))
                data.update()
            _restore_groups(source, base, obj, ids)
            obj["remi_lod_level"] = level
            obj["remi_lod_source"] = source
            obj.hide_render = True
            obj.hide_set(True)
            objects.append(obj)
        return len(f), objects
    finally:
        bpy.data.objects.remove(base, do_unlink=True)
        if not mesh.users:
            bpy.data.meshes.remove(mesh)


def create_lods(source, *, levels=3, ratio=0.5, progress=None):
    """Keep LOD0 untouched. All levels refer to its evaluated vertices and face corners."""
    if isinstance(levels, bool) or not isinstance(levels, int) or not 1 <= levels <= 6:
        raise ValueError("Choose between 1 and 6 reduced LODs")
    if not math.isfinite(ratio) or not 0.05 <= ratio <= 0.95:
        raise ValueError("Choose a Keep per Level fraction between 0.05 and 0.95")
    sources = list(source) if isinstance(source, (list, tuple)) else [source]
    if not sources or any(obj is None or obj.type != "MESH" or not obj.data.polygons for obj in sources):
        raise ValueError("Choose mesh objects with faces")
    context = bpy.context
    if context.mode != "OBJECT":
        raise ValueError("Switch to Object Mode before creating LODs")
    if any(obj.name not in context.view_layer.objects for obj in sources):
        raise ValueError("The LOD source must be in the active view layer")
    before = _snapshot()
    status = progress or (lambda phase, fraction: None)
    try:
        collection = bpy.data.collections.new(sources[0].name + " · LODs")
        context.scene.collection.children.link(collection)
        collection["remi_lod_source"] = sources[0]
        initial_count = 0
        groups = [[] for _ in range(levels)]
        for index, src in enumerate(sources):
            status(f"Reducing {src.name} with Remi", index/len(sources))
            count, parts = _reduce(context, src, collection, levels, ratio)
            initial_count += count
            for group, part in zip(groups, parts, strict=True):
                group.append(part)
        reports = [{"level": 0, "triangles": initial_count, "objects": sources}]
        for level, parts in enumerate(groups, 1):
            count = sum(len(obj.data.polygons) for obj in parts)
            if count >= reports[-1]["triangles"]:
                raise RuntimeError(f"LOD{level} cannot reduce further while preserving seams and boundaries")
            reports.append({"level": level, "triangles": count,
                            "target_triangles": max(1, int(initial_count*ratio**level)), "objects": parts})
        status("LODs created in Blender; all original maps shared", 1.0)
        return {"sources": sources, "objects": [obj for group in groups for obj in group],
                "collection": collection, "levels": reports}
    except Exception:
        _discard_new(before)
        raise
