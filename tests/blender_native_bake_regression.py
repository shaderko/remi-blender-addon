"""Blender array adapter, packed maps, mirrored transforms and error behavior."""
from pathlib import Path
import sys
from unittest.mock import patch
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from remi.features.bake import engine

bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
bpy.ops.mesh.primitive_plane_add()
source = bpy.context.active_object
source.scale = (-1.25, 2, 1)
source.location = (1, 2, 3)
target = source.copy()
target.data = source.data.copy()
bpy.context.collection.objects.link(target)
material = bpy.data.materials.new("Paint")
source.data.materials.append(material)
material.use_nodes = True
tree = material.node_tree
shader = tree.nodes["Principled BSDF"]
packed = tree.nodes.new("ShaderNodeTexImage")
packed.image = bpy.data.images.new("Packed", 1, 1, float_buffer=True)
packed.image.colorspace_settings.name = "Non-Color"
packed.image.pixels[:] = (0.1, 0.25, 0.75, 1)
split = tree.nodes.new("ShaderNodeSeparateColor")
tree.links.new(packed.outputs["Color"], split.inputs[0])
tree.links.new(split.outputs[1], shader.inputs["Roughness"])
tree.links.new(split.outputs[2], shader.inputs["Metallic"])
vertex = tree.nodes.new("ShaderNodeVertexColor")
colors = source.data.color_attributes.new(name="Paint", type="FLOAT_COLOR", domain="CORNER")
vertex.layer_name = colors.name
for c in colors.data:
    c.color = (0.5, 0.0, 0.0, 1.0)
tree.links.new(vertex.outputs["Color"], shader.inputs["Base Color"])
normal = tree.nodes.new("ShaderNodeNormalMap")
tex = tree.nodes.new("ShaderNodeTexImage")
tex.image = bpy.data.images.new("Normal", 1, 1, float_buffer=True)
tex.image.colorspace_settings.name = "Non-Color"
tex.image.pixels[:] = (0.5, 0.8, 0.9, 1)
tree.links.new(tex.outputs["Color"], normal.inputs["Color"])
tree.links.new(normal.outputs["Normal"], shader.inputs["Normal"])
bpy.context.view_layer.update()
scene = bpy.context.scene
before = scene.render.engine, scene.cycles.samples, tuple(bpy.context.selected_objects)
expected = dict(diffuse=(0.735, 0, 0), roughness=(.25,)*3, metallic=(.75,)*3,
                normal=(.5, .8, .9), ao=(1.,)*3)
result = engine.bake_textures(source, target, 64, "Adapter", auto_cage=True,
                              auto_unwrap=False, passes=tuple(expected))
assert result["success"], result
assert result["report"]["direct"] and result["report"]["hits"] == 4096, result
assert before == (scene.render.engine, scene.cycles.samples, tuple(bpy.context.selected_objects))
assert source.data.materials[0] == material
for key, wanted in expected.items():
    img = bpy.data.images["Adapter_" + key]
    rgb = np.array(img.pixels[:]).reshape(-1,4)[:,:3]
    assert np.allclose(rgb, wanted, atol=.005), (key, rgb.min(axis=0), rgb.max(axis=0))

# Losing the compiled module must fail cleanly without another backend.
with patch.object(engine.native_bridge, "engine", side_effect=RuntimeError("Native module missing")):
    result = engine.bake_textures(source, target, 64, "Unavailable", auto_unwrap=False)
assert not result["success"] and "Native module missing" in result["error"], result
assert bpy.data.images.get("Unavailable_diffuse") is None
assert before == (scene.render.engine, scene.cycles.samples, tuple(bpy.context.selected_objects))

# A linked procedural node must not silently bake its default socket value.
noise = tree.nodes.new("ShaderNodeTexNoise")
tree.links.new(noise.outputs["Color"], shader.inputs["Base Color"])
previous = target.data.materials[0]
result = engine.bake_textures(source, target, 64, "Unsupported", auto_cage=True,
                              auto_unwrap=False, passes=("diffuse",))
assert not result["success"] and "direct image" in result["error"], result
assert bpy.data.images.get("Unsupported_diffuse") is None
assert target.data.materials[0] == previous
print("REMI_NATIVE_BAKE_OK")
