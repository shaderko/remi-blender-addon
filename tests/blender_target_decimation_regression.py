"""Exercise the native bridge with no external Python wheels or disk exchange."""
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import remi
from remi.features.remesh.decimation import create_candidate
from remi.features.remesh.geometry_nodes import ensure_remi_node_group
from remi.features.remesh.service import create_candidate as rebuild


def run():
    settings = bpy.context.scene.remi_settings
    tree = ensure_remi_node_group()
    voxel = next(i for i in tree.interface.items_tree if i.name == "Voxel Size")
    voxel.min_value = .001
    assert next(i for i in ensure_remi_node_group().interface.items_tree if i.name == "Voxel Size").min_value < 1 / 1024
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=6, radius=.5, location=(3, 1, 0))
    source = bpy.context.object
    settings.decimation_target_faces = 2000
    settings.decimation_passes = 20
    settings.target_percentage = .5
    result, error, passes = create_candidate(source, settings)
    assert not error, error
    assert len(result.data.polygons) == 2000 and len(passes) == 1 and passes[0]["reached"]
    assert result.matrix_world == source.matrix_world

    settings.decimation_target_vertices = 777
    settings.decimation_distance_power = 1
    result, error, passes = create_candidate(source, settings)
    assert not error and len(result.data.vertices) == 777, error
    assert passes[0]["output_vertices"] == 777 and passes[0]["reached"]
    assert len(source.data.vertices) == 10242
    settings.decimation_distance_power = 0

    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32)
    source = bpy.context.object
    source.data.uv_layers.active.name = "Render UV"
    for name in ("North", "South"):
        source.data.materials.append(bpy.data.materials.new(name))
    for poly in source.data.polygons:
        poly.material_index = int(poly.center.z < 0)
    colors = source.data.color_attributes.new(name="Tint", domain="POINT", type="FLOAT_COLOR")
    colors.data.foreach_set("color", np.tile(np.array([.1, .2, .5, 1.], dtype=np.float32), len(colors.data)))
    settings.decimation_with_texture = True
    result, error, passes = create_candidate(source, settings)
    assert not error, error
    assert len(result.data.vertices) == 777 and len(source.data.vertices) > 777
    assert list(result.data.materials) == list(source.data.materials)
    assert result.data.uv_layers.active.name == "Render UV"
    np.testing.assert_allclose(result.data.color_attributes["Tint"].data[0].color[:], [.1, .2, .5, 1])
    assert all(p.material_index == int(p.center.z < 0) for p in result.data.polygons)
    uv = np.array([c.uv[:] for c in result.data.uv_layers.active.data]).reshape(-1, 3, 2)
    assert np.isfinite(uv).all() and np.ptp(uv[:, :, 0], axis=1).max() < .5

    settings.remesh_backend = "NATIVE"
    settings.voxel_size = .05
    settings.voxel_surface_offset = 0
    mesh, error, report = rebuild(source, settings, apply_result=True)
    assert not error and report["backend"] == "NATIVE", error
    assert not mesh.modifiers and not mesh.data.validate()
    assert abs(np.median([v.co.length for v in mesh.data.vertices]) - 1) < .005
    print("REMI_TARGET_AND_SAVED_NODE_LIMIT_OK", passes)


remi.register()
try:
    run()
finally:
    remi.unregister()
