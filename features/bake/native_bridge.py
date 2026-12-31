"""Translate evaluated Blender meshes and simple material inputs to remi-bake arrays."""

import time

import bpy
import numpy as np

from ...blender.splat_projection import projection_mesh
from ...integrations.bake import engine


def _read(collection, field, width, dtype=np.float32):
    values = np.empty((len(collection), width), dtype=dtype)
    collection.foreach_get(field, values.ravel())
    return values


def _linked(socket):
    if not socket.is_linked:
        return None
    output = socket.links[0].from_socket
    while output.node.type == "REROUTE":
        socket = output.node.inputs[0]
        if not socket.is_linked:
            raise ValueError("Disconnected reroute in bake material")
        output = socket.links[0].from_socket
    if output.node.mute:
        raise ValueError(f"Muted node in bake material: {output.node.name}")
    return output


class _Inputs:
    def __init__(self, passes):
        self.passes = passes
        self.images = []
        self.image_indices = {}
        self.materials = []

    def image_index(self, image):
        if image not in self.image_indices:
            width, height = image.size
            if (not width or not height or image.source not in {"FILE", "GENERATED"}
                    or len(image.pixels) != width * height * 4):
                raise ValueError(f"Expected a single readable RGBA image for {image.name}")
            space = image.colorspace_settings.name
            if space not in {"sRGB", "Non-Color", "Linear Rec.709", "Linear", "Raw"}:
                raise ValueError(f"Unsupported color space on {image.name}: {space}")
            pixels = np.empty((height, width, 4), dtype=np.float32)
            image.pixels.foreach_get(pixels.ravel())
            # Blender exposes byte buffers in file space and float buffers in linear space.
            self.image_indices[image] = len(self.images)
            self.images.append((pixels, space == "sRGB" and not image.is_float))
        return self.image_indices[image]

    def texture(self, output):
        channel = None
        if output.node.type == "SEPARATE_COLOR" and output.node.mode == "RGB":
            channel = list(output.node.outputs).index(output)
            output = _linked(output.node.inputs[0])
        if output is None or output.node.type != "TEX_IMAGE" or output.name != "Color":
            raise ValueError("Mesh bake expects a direct image texture or an RGB channel")
        node = output.node
        if (node.image is None or node.projection != "FLAT"
                or node.interpolation not in {"Linear", "Closest"}
                or node.extension not in {"REPEAT", "EXTEND"}):
            raise ValueError(f"Unsupported image or sampler on {node.name}")
        coord = _linked(node.inputs["Vector"])
        uv = ""
        if coord is not None:
            if coord.node.type == "UVMAP":
                uv = coord.node.uv_map
            elif coord.node.type != "TEX_COORD" or coord.name != "UV":
                raise ValueError(f"Expected UV coordinates on {node.name}")
        self.uv_names.add(uv or self.render_uv)
        return (self.image_index(node.image), node.extension == "REPEAT",
                node.interpolation == "Closest", channel)

    def material(self, mat):
        if not mat or self.passes == {"ao"}:
            return {}
        if not mat.node_tree or not mat.use_nodes:
            return dict(diffuse=tuple(mat.diffuse_color[:3]), roughness=mat.roughness, metallic=mat.metallic)
        output = mat.node_tree.get_output_node("ALL")
        shader = _linked(output.inputs["Surface"]) if output else None
        if shader is None or shader.node.type != "BSDF_PRINCIPLED":
            raise ValueError(f"Mesh bake needs a Principled BSDF on '{mat.name}'")
        result = {}
        for key, name in (("diffuse", "Base Color"), ("roughness", "Roughness"),
                          ("metallic", "Metallic"), ("normal", "Normal")):
            if key not in self.passes:
                continue
            socket = shader.node.inputs[name]
            link = _linked(socket)
            if key == "normal":
                if link is None:
                    continue
                node = link.node
                if (node.type != "NORMAL_MAP" or node.space != "TANGENT"
                        or node.inputs["Strength"].is_linked):
                    raise ValueError(f"Expected a tangent-space Normal Map on '{mat.name}'")
                self.uv_names.add(node.uv_map or self.render_uv)
                result["normal_strength"] = node.inputs["Strength"].default_value
                result[key] = self.texture(_linked(node.inputs["Color"]))
            elif link is None:
                result[key] = tuple(socket.default_value[:3]) if key == "diffuse" else socket.default_value
            elif link.node.type in {"VERTEX_COLOR", "ATTRIBUTE"} and link.name == "Color":
                attr = getattr(link.node, "layer_name", "") or getattr(link.node, "attribute_name", "")
                self.color_names.add(attr)
                result[key] = "vertex"
            else:
                result[key] = self.texture(link)
        return result

    def source(self, obj, depsgraph):
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.data
        mesh.calc_loop_triangles()
        tris = mesh.loop_triangles
        if not len(tris):
            raise ValueError(f"'{obj.name}' has no source triangles")
        vertices = _read(tris, "vertices", 3, np.int32)
        loops = _read(tris, "loops", 3, np.int32)
        slots = _read(tris, "material_index", 1, np.int32).ravel()
        self.render_uv = next((uv.name for uv in mesh.uv_layers if uv.active_render), "")
        self.uv_names, self.color_names = set(), set()
        offset = len(self.materials)
        used, indices = np.unique(slots, return_inverse=True)
        for i in used:
            mat = evaluated.material_slots[int(i)].material if i < len(evaluated.material_slots) else None
            self.materials.append(self.material(mat))

        matrix = np.asarray(evaluated.matrix_world, dtype=np.float32)
        linear = matrix[:3, :3]
        positions = _read(mesh.vertices, "co", 3) @ linear.T + matrix[:3, 3]
        try:
            inverse = np.linalg.inv(linear)
        except np.linalg.LinAlgError as error:
            raise ValueError(f"Cannot bake '{obj.name}' with zero scale") from error
        normals = _read(mesh.corner_normals, "vector", 3) @ inverse
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-20)
        data = dict(positions=positions[vertices], normals=normals[loops],
                    materials=indices.astype(np.int32) + offset)
        if self.color_names:
            if len(self.color_names) != 1:
                raise ValueError("Mesh bake needs a single source color attribute per object")
            name = self.color_names.pop()
            attrs = mesh.color_attributes
            layer = attrs.get(name) if name else (attrs[attrs.render_color_index] if attrs else None)
            if layer is None or layer.domain not in {"POINT", "CORNER"}:
                raise ValueError(f"Missing color attribute on '{obj.name}'")
            data["colors"] = _read(layer.data, "color", 4)[:, :3][vertices if layer.domain == "POINT" else loops]
        if not self.uv_names:
            data["uvs"] = np.zeros((len(tris), 3, 2), dtype=np.float32)
            return data
        if len(self.uv_names) != 1:
            raise ValueError("Mesh bake needs a single source UV map per object")
        layer = mesh.uv_layers.get(self.uv_names.pop())
        if layer is None:
            raise ValueError(f"Missing texture UV map on '{obj.name}'")
        data["uvs"] = _read(layer.data, "uv", 2)[loops]
        if any("normal" in m for m in self.materials[offset:]):
            mesh.calc_tangents(uvmap=layer.name)
            tangents = _read(mesh.loops, "tangent", 3) @ linear.T
            tangents -= normals * np.sum(tangents * normals, axis=1, keepdims=True)
            tangents /= np.maximum(np.linalg.norm(tangents, axis=1, keepdims=True), 1e-20)
            signs = _read(mesh.loops, "bitangent_sign", 1).ravel()
            data["tangents"] = tangents[loops]
            data["tangent_signs"] = signs[loops] * (-1.0 if np.linalg.det(linear) < 0 else 1.0)
        return data


def bake(sources, target, size, passes, auto_cage, extrusion, distance, samples, progress):
    module = engine()
    context = bpy.context
    inputs = _Inputs(set(passes))
    depsgraph = context.evaluated_depsgraph_get()
    source_data = [inputs.source(obj, depsgraph) for obj in sources]
    target_data = projection_mesh(context, target)
    start = time.perf_counter()
    maps = module.bake(source_data, target_data, inputs.materials, inputs.images,
                       texture_size=size, passes=passes, auto_cage=auto_cage, extrusion=extrusion, distance=distance,
                       ao_samples=samples, progress=progress)
    maps["report"]["native_seconds"] = time.perf_counter() - start
    return maps


def write_images(images, maps, size):
    # Reuse a single RGBA buffer for all passes, including monochrome maps.
    rgba = np.ones((size * size, 4), dtype=np.float32)
    for channel, image in images.items():
        raw = np.frombuffer(maps[channel], dtype=np.uint8).reshape((size * size, -1))
        np.multiply(raw, np.float32(1 / 255), out=rgba[:, :3])
        image.pixels.foreach_set(rgba.ravel())
        image.update()
