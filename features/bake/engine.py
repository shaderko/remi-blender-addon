"""Blender UV preparation and material assignment for the remi-bake extension."""

import time

import bpy

from ..uv.engine import ensure_remi_uv
from ..uv.engine.blender_bridge import validate_existing_uv
from . import native_bridge


def _ensure_uv(
    obj: bpy.types.Object,
    method: str = "REMI",
    island_margin: float = 0.02,
    auto_unwrap: bool = True,
    profile: str = "NORMAL_BAKE",
    texture_size: int = 2048,
    margin_px: int = 4,
    preserve_existing_seams: bool = True,
):
    """Ensure the target has UVs, optionally generating them automatically."""
    if obj.data.uv_layers:
        # Reuse unchanged verified maps, but never confuse layer existence with
        # validity. This does not regenerate or alter artist UVs that pass.
        stats = validate_existing_uv(obj)
        if stats is not None and stats.valid:
            return True
    if not auto_unwrap:
        return False

    # Read old preset values without dispatching to Blender UV operators.
    if method in {"LIGHTMAP", "SMART"}:
        profile = "LIGHTMAP" if method == "LIGHTMAP" else "BALANCED"
        margin_px = round(texture_size * island_margin)
    result = ensure_remi_uv(
        obj, profile_id=profile, texture_size=texture_size, margin_px=margin_px,
        preserve_existing_seams=preserve_existing_seams, replace_existing=True,
    )
    if not result.success:
        print(f"Baking: Remi UV failed on '{obj.name}': {result.error}")
    return result.success


def _create_bake_images(
    name_prefix: str,
    size: int,
    channels: tuple[str, ...],
    *,
    reuse_existing: bool = True,
) -> dict:
    """Create or reuse blank image textures for the requested bake channels."""
    images = {}
    # Albedo is color-managed for display; data maps are Non-Color.
    for key, suffix, color, cs in [
        ("diffuse", "_diffuse", (0.5, 0.5, 0.5, 1.0), "sRGB"),
        ("roughness", "_roughness", (0.5, 0.5, 0.5, 1.0), "Non-Color"),
        ("metallic", "_metallic", (0.0, 0.0, 0.0, 1.0), "Non-Color"),
        ("normal", "_normal", (0.5, 0.5, 1.0, 1.0), "Non-Color"),
        ("ao", "_ao", (1.0, 1.0, 1.0, 1.0), "Non-Color"),
    ]:
        if key not in channels:
            continue
        image_name = f"{name_prefix}{suffix}"
        img = bpy.data.images.get(image_name) if reuse_existing else None
        if img is None:
            img = bpy.data.images.new(name=image_name, width=size, height=size, alpha=True)
        elif img.size[0] != size or img.size[1] != size:
            img.scale(size, size)
        img.generated_color = color
        img.colorspace_settings.name = cs
        img.file_format = "PNG"
        images[key] = img
    return images


def _build_bake_material(
    obj: bpy.types.Object,
    images: dict,
    name_prefix: str = "",
    *,
    reuse_existing: bool = True,
):
    """Assign the baked maps to every target material slot."""
    material_name = f"{name_prefix or obj.name}_baked"
    mat = bpy.data.materials.get(material_name) if reuse_existing else None
    if mat is None:
        mat = bpy.data.materials.new(name=material_name)
    mat.use_nodes = True
    mat.blend_method = "OPAQUE"
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links

    bsdf = next((node for node in nodes if node.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (400, 0)
    out = next((node for node in nodes if node.type == "OUTPUT_MATERIAL"), None)
    if out is None:
        out = nodes.new("ShaderNodeOutputMaterial")
        out.location = (700, 0)
    if not bsdf.outputs["BSDF"].is_linked:
        links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    def texture(key, y):
        name = f"bake_{key}"
        node = nodes.get(name)
        if node is None or node.type != "TEX_IMAGE":
            node = nodes.new("ShaderNodeTexImage")
            node.location = (-200, y)
            node.name = node.label = name
            node.select = False
        node.image = images[key]
        return node

    for key, socket, y in (("diffuse", "Base Color", 400),
                           ("roughness", "Roughness", 150),
                           ("metallic", "Metallic", -600)):
        if key in images:
            links.new(texture(key, y).outputs["Color"], bsdf.inputs[socket])
    if "normal" in images:
        nmap = nodes.get("bake_normal_map")
        if nmap is None or nmap.type != "NORMAL_MAP":
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.name = "bake_normal_map"
            nmap.location = (50, -100)
        links.new(texture("normal", -100).outputs["Color"], nmap.inputs["Color"])
        links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
    if "ao" in images:
        # The Board exporter connects AO to the glTF occlusion socket.
        texture("ao", -350)

    if obj.data.materials:
        for index in range(len(obj.data.materials)):
            obj.data.materials[index] = mat
    else:
        obj.data.materials.append(mat)


def bake_textures(
    source_original: bpy.types.Object | list[bpy.types.Object],
    target_result: bpy.types.Object,
    texture_size: int = 2048,
    final_name: str = "",
    uv_method: str = "REMI",
    uv_island_margin: float = 0.02,
    uv_profile: str = "NORMAL_BAKE",
    uv_margin_px: int = 4,
    uv_preserve_seams: bool = True,
    auto_unwrap: bool = True,
    recalc_normals: bool = False,
    cage_extrusion: float = 0.1,
    max_ray_distance: float = 0.0,
    auto_cage: bool = False,
    passes: tuple[str, ...] = ("diffuse", "roughness", "normal", "ao"),
    reuse_outputs: bool = True,
    ao_samples: int = 16,
    progress=None,
) -> dict:
    """Bake evaluated meshes into a target atlas. Callers own the source objects."""
    start = time.perf_counter()
    img_base = final_name or target_result.name
    valid_passes = ("diffuse", "roughness", "normal", "ao", "metallic")
    passes = tuple(channel for channel in passes if channel in valid_passes)
    if not passes:
        return {"success": False, "images": [], "error": "No valid bake passes selected"}

    if not _ensure_uv(
        target_result,
        method=uv_method,
        island_margin=uv_island_margin,
        auto_unwrap=auto_unwrap,
        profile=uv_profile,
        texture_size=texture_size,
        margin_px=uv_margin_px,
        preserve_existing_seams=uv_preserve_seams,
    ):
        return {
            "success": False,
            "images": [],
            "error": f"'{target_result.name}' has no UV map. Enable Auto Unwrap or unwrap the target first.",
        }

    if recalc_normals:
        bpy.context.view_layer.objects.active = target_result
        target_result.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.normals_make_consistent(inside=False)
        bpy.ops.object.mode_set(mode="OBJECT")

    source_objects = source_original if isinstance(source_original, (list, tuple)) else [source_original]
    try:
        bpy.context.view_layer.update()
        maps = native_bridge.bake(
            source_objects, target_result, texture_size, passes,
            auto_cage, cage_extrusion, max_ray_distance, ao_samples, progress,
        )
        report = maps.pop("report")
        if not report["hits"] and auto_cage:
            raise ValueError("No matching source surface. Check mesh alignment.")
        images = _create_bake_images(img_base, texture_size, passes, reuse_existing=reuse_outputs)
        native_bridge.write_images(images, maps, texture_size)
        target_result.data.uv_layers.active.active_render = True
        _build_bake_material(target_result, images, img_base, reuse_existing=reuse_outputs)
        report["bake_seconds"] = time.perf_counter() - start
        return {"success": True, "images": list(images), "report": report}
    except (ValueError, RuntimeError) as error:
        return {"success": False, "images": [], "error": f"Mesh bake failed: {error}"}
