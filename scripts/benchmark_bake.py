"""Headless Blender benchmark, including mesh extraction, UV check and image writes."""
import argparse
import json
import math
from pathlib import Path
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import remi
from remi.features.bake import engine

parser = argparse.ArgumentParser()
parser.add_argument("--size", type=int, default=1024)
parser.add_argument("--segments", type=int, default=128)
parser.add_argument("--samples", type=int, default=16)
parser.add_argument("--save", type=Path)
args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
remi.register()
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
bpy.ops.mesh.primitive_uv_sphere_add(segments=args.segments, ring_count=args.segments // 2)
source = bpy.context.object
for v in source.data.vertices:
    x, y, z = v.co
    v.co *= 1 + .025 * math.cos(14 * x) * math.cos(19 * y) * math.cos(9 * z)
source.data.update()
bpy.ops.object.shade_smooth()
mat = bpy.data.materials.new("Paint")
source.data.materials.append(mat)
mat.use_nodes = True
tree = mat.node_tree
bsdf = tree.nodes["Principled BSDF"]
bsdf.inputs["Roughness"].default_value = .23
tex = tree.nodes.new("ShaderNodeTexImage")
tex.image = bpy.data.images.new("Gradient", 256, 256)
y, x = np.indices((256, 256), dtype=np.float32) / 255
tex.image.pixels.foreach_set(np.stack((x, y, 1-x, np.ones_like(x)), axis=-1).ravel())
tex.image.update()
tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=.985)
target = bpy.context.object
bpy.ops.object.shade_smooth()
bpy.context.view_layer.update()
for obj in (source, target):
    obj.data.calc_loop_triangles()
counts = [len(obj.data.loop_triangles) for obj in (source, target)]
start = time.perf_counter()
result = engine.bake_textures(source, target, texture_size=args.size, final_name="Bench",
                              auto_cage=True, reuse_outputs=False, ao_samples=args.samples)
elapsed = time.perf_counter() - start
assert result["success"] and result["report"]["backend"] == "remi-bake", result
print("BENCH", json.dumps(dict(size=args.size, triangles=counts, seconds=elapsed,
                               report=result["report"])), flush=True)
if args.save:
    data = {}
    for channel in result["images"]:
        pixels = np.empty(args.size**2*4, np.float32)
        bpy.data.images["Bench_" + channel].pixels.foreach_get(pixels)
        data[channel] = pixels.reshape(args.size, args.size, 4)
    np.savez(args.save, **data)
remi.unregister()
