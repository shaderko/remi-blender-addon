"""Bake multiple face materials without modifying source geometry or shaders."""
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from remi.features.bake.engine import bake_textures

bpy.ops.mesh.primitive_cube_add()
source = bpy.context.object
source.scale = (2, 3, 4)
colors = [(1, 0, 0, 1), (0, 1, 0, 1)]
for name, color in zip(("Red", "Green"), colors):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = color
    source.data.materials.append(material)
for face in source.data.polygons:
    face.material_index = face.index % 2
indices = [face.material_index for face in source.data.polygons]
materials = list(source.data.materials)
target = source.copy()
target.data = source.data.copy()
bpy.context.collection.objects.link(target)
objects = set(bpy.data.objects)

size = 128
result = bake_textures(source, target, size, "Slots", passes=("diffuse",), auto_cage=True)
assert result["success"] and result["report"]["direct"], result
pixels = np.array(bpy.data.images["Slots_diffuse"].pixels[:]).reshape(size, size, 4)
uvs = target.data.uv_layers.active.data
for face in target.data.polygons:
    u, v = np.mean([tuple(uvs[i].uv) for i in face.loop_indices], axis=0)
    assert np.allclose(pixels[int(v*size), int(u*size)], colors[indices[face.index]])
assert len(set(target.data.materials)) == 1
assert set(bpy.data.objects) == objects
assert list(source.data.materials) == materials
assert [face.material_index for face in source.data.polygons] == indices
assert tuple(source.scale) == (2, 3, 4)
print("REMI_BAKE_MATERIAL_SLOTS_OK")
