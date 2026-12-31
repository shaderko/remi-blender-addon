"""Board texture inputs, native projection, mirrored tangents and fresh packed material images."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from unittest import mock

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if "remi" not in sys.modules:
    spec = importlib.util.spec_from_file_location("remi", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    remi = importlib.util.module_from_spec(spec)
    sys.modules["remi"] = remi
    spec.loader.exec_module(remi)
else:
    remi = sys.modules["remi"]

from remi.blender.gaussian_splats import import_splats
from remi.blender.splat_projection import (
    apply_projection_material,
    export_mesh_archive,
    import_projection_result,
    projection_available,
    projection_mesh,
    projection_preview,
    resolve_splat_source,
    source_label,
    write_world_splat_archive,
    _load_image,
)
from remi.integrations.splat_texture import bake
from remi.integrations.triposplat.splat_data import save, save_native
from remi.features.board.gaussian_texture import prepare_uv


def make_mesh():
    mesh = bpy.data.meshes.new("ProjectionPlane")
    mesh.from_pydata(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        [],
        [(0, 1, 2), (0, 2, 3)],
    )
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for loop, uv in zip(mesh.loops, [(0, 0), (1, 0), (1, 1), (0, 0), (1, 1), (0, 1)]):
        uv_layer.data[loop.index].uv = uv
    obj = bpy.data.objects.new("ProjectionPlane", mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj


def make_png(path, rgba):
    image = bpy.data.images.new(f"test_{path.stem}", 2, 2)
    image.pixels = list(rgba) * 4
    image.filepath_raw = str(path)
    image.file_format = "PNG"
    image.save()
    return path


remi.register()
try:
    assert hasattr(bpy.context.scene, "remi_texture")
    assert "project_splats" not in dir(bpy.ops.remi)
    assert "project_view" not in dir(bpy.ops.remi)
    assert "create_textured_mesh" in dir(bpy.ops.remi_board)

    with tempfile.TemporaryDirectory(prefix="remi-texture-test-") as directory:
        directory = Path(directory)
        splat_archive = directory / "splats.npz"
        save(splat_archive, {
            "positions": np.array([[0.5, 0.5, 0.0]], dtype=np.float32),
            "scales": np.array([[0.4, 0.4, 0.01]], dtype=np.float32),
            "rotations": np.array([[1, 0, 0, 0]], dtype=np.float32),
            "opacities": np.array([1.0], dtype=np.float32),
            "sh_dc": np.array([[0.0, 0.0, 0.0]], dtype=np.float32),
        })
        splat = import_splats(bpy.context, splat_archive)

        mesh = make_mesh()
        assert resolve_splat_source(mesh) == (None, None)
        mesh["remi_splat_source"] = splat
        resolved, archive = resolve_splat_source(mesh)
        assert resolved is splat and archive is None
        assert source_label(resolved, archive) == splat.name

        # Projection exports the mesh in world space, so the splat archive must
        # be transformed into the same frame before the worker sees it.
        splat.location = (2.0, 3.0, 0.0)
        splat.rotation_euler = (0.0, 0.0, 3.141592653589793 / 2.0)
        splat.scale = (2.0, 2.0, 2.0)
        bpy.context.view_layer.update()
        world_archive = directory / "splats_world.npz"
        write_world_splat_archive(splat, world_archive)
        from remi.integrations.triposplat.splat_data import load
        world = load(world_archive)
        assert np.allclose(world["positions"][0], (1.0, 4.0, 0.0), atol=1e-5)
        splat.location = (0.0, 0.0, 0.0)
        splat.rotation_euler = (0.0, 0.0, 0.0)
        splat.scale = (1.0, 1.0, 1.0)

        bpy.context.scene.remi_generation.python = ""
        bpy.context.view_layer.update()
        assert prepare_uv(mesh, 1024, lambda *_: None) == "EXISTING"
        inputs = projection_mesh(bpy.context, mesh)
        options = dict(texture_size=64, match_distance=0.02, layer_width=0.005, normal_smoothing=2)
        cloud = directory / "cloud.splat"
        save_native(cloud, load(splat_archive))
        with mock.patch("subprocess.Popen", side_effect=AssertionError("External projector launched")):
            local_maps = bake(inputs, splat_archive, options, lambda *_: None)
            cloud_maps = bake(inputs, cloud, options, lambda *_: None)
        assert local_maps == cloud_maps
        assert local_maps["report"]["hits"] > 2000
        for key in ("albedo", "normal", "confidence"):
            assert local_maps[key].startswith(b"\x89PNG")
        def stop(*_):
            raise InterruptedError("cancelled")
        try:
            bake(inputs, cloud, options, stop)
        except InterruptedError:
            pass
        else:
            raise AssertionError("Cancellation ignored")

        exchange = directory / "mesh.npz"
        export_mesh_archive(bpy.context, mesh, exchange)
        with np.load(exchange, allow_pickle=False) as data:
            assert data["positions"].shape == (2, 3, 3)
            assert data["normals"].shape == (2, 3, 3)
            assert data["uvs"].shape == (2, 3, 2)
            assert data["tangents"].shape == (2, 3, 3)
            assert data["tangent_signs"].shape == (2, 3)
            assert data["vertex_indices"].shape == (2, 3)
            assert np.allclose(data["tangents"], [1, 0, 0])
            assert np.allclose(data["tangent_signs"], 1)
            assert data["triangle_count"] == 2
            assert np.allclose(data["positions"][0, 0], (0, 0, 0))
        mesh.scale = (-1, 1, 1)
        bpy.context.view_layer.update()
        export_mesh_archive(bpy.context, mesh, directory / "mirrored_mesh.npz")
        with np.load(directory / "mirrored_mesh.npz", allow_pickle=False) as data:
            assert np.allclose(data["tangents"], [-1, 0, 0])
            assert np.allclose(data["tangent_signs"], -1)
            assert data["orientation_sign"] == -1
        mesh.scale = (1, 1, 1)
        bpy.context.view_layer.update()

        # A formally valid but tiny atlas should be recharted on the worker copy.
        for loop in mesh.data.uv_layers.active.data:
            loop.uv *= 0.02
        assert prepare_uv(mesh, 1024, lambda *_: None) != "EXISTING"
        assert prepare_uv(mesh, 1024, lambda *_: None) == "EXISTING"

        paths = {
            "albedo": str(make_png(directory / "albedo.png", (1.0, 0.0, 0.0, 1.0))),
            "normal": str(make_png(directory / "normal.png", (0.5, 0.5, 1.0, 1.0))),
            "confidence": str(make_png(directory / "confidence.png", (0.8, 0.8, 0.8, 1.0))),
            "report": str(directory / "report.json"),
        }
        # A new filepath must not reload the old packed bytes into the new bake.
        old_png = make_png(directory / "packed_old.png", (1.0, 0.0, 0.0, 1.0))
        new_png = make_png(directory / "packed_new.png", (0.0, 1.0, 0.0, 1.0))
        old_image = _load_image("Packed rebake regression", old_png, "sRGB", True)
        new_image = _load_image("Packed rebake regression", new_png, "sRGB", True)
        assert old_image is not new_image
        assert old_image.pixels[0] > 0.9 and old_image.pixels[1] < 0.01
        assert new_image.pixels[1] > 0.9 and new_image.pixels[0] < 0.01
        assert old_image.packed_file is not None and new_image.packed_file is not None
        (directory / "report.json").write_text("{}", encoding="utf-8")
        material = import_projection_result(
            mesh, paths, source_label_value=splat.name, pack_images=False
        )
        assert projection_available(mesh)
        assert projection_preview(mesh) == "TEXTURE"
        assert mesh.data.materials[0] == material
        assert mesh["remi_texture_albedo"] == paths["albedo"]
        apply_projection_material(mesh, "CONFIDENCE")
        assert projection_preview(mesh) == "CONFIDENCE"
        assert mesh.data.materials[0].name.endswith("projected confidence")
        apply_projection_material(mesh, "TEXTURE")
        assert projection_preview(mesh) == "TEXTURE"

        # Keep Baked reuses a normal map that was already wired into the mesh
        # (for example by the existing Bake Normal action) instead of replacing
        # it with the splat-derived map.
        baked_image = bpy.data.images.new("BakedShapeNormal", 2, 2)
        baked = bpy.data.materials.new("BakedShape")
        baked.use_nodes = True
        baked_nodes = baked.node_tree.nodes
        baked_links = baked.node_tree.links
        baked_nodes.clear()
        baked_out = baked_nodes.new("ShaderNodeOutputMaterial")
        baked_bsdf = baked_nodes.new("ShaderNodeBsdfPrincipled")
        baked_tex = baked_nodes.new("ShaderNodeTexImage")
        baked_tex.image = baked_image
        baked_map = baked_nodes.new("ShaderNodeNormalMap")
        baked_links.new(baked_bsdf.outputs["BSDF"], baked_out.inputs["Surface"])
        baked_links.new(baked_tex.outputs["Color"], baked_map.inputs["Color"])
        baked_links.new(baked_map.outputs["Normal"], baked_bsdf.inputs["Normal"])
        mesh.data.materials.clear()
        mesh.data.materials.append(baked)
        import_projection_result(
            mesh,
            paths,
            source_label_value=splat.name,
            pack_images=False,
            normal_mode="EXISTING",
        )
        projected = mesh.data.materials[0]
        normal_node = next(node for node in projected.node_tree.nodes if node.name == "remi_projected_normal")
        assert normal_node.image == baked_image
        assert mesh["remi_texture_normal_mode"] == "EXISTING"

        # Import two whole-mesh packed bakes through the Board material path.
        # Both color and normal must move to the new datablocks on the second run.
        first_paths = dict(paths, albedo=str(old_png), normal=str(old_png))
        second_paths = dict(paths, albedo=str(new_png), normal=str(new_png))
        import_projection_result(mesh, first_paths, pack_images=True)
        first_color = bpy.data.images[mesh["remi_texture_albedo_image"]]
        first_normal = bpy.data.images[mesh["remi_texture_normal_image"]]
        import_projection_result(mesh, second_paths, pack_images=True)
        second_color = bpy.data.images[mesh["remi_texture_albedo_image"]]
        second_normal = bpy.data.images[mesh["remi_texture_normal_image"]]
        assert second_color is not first_color and second_normal is not first_normal
        assert first_color.pixels[0] > 0.9 and second_color.pixels[1] > 0.9
        assert second_normal.pixels[1] > 0.9 and second_normal.packed_file is not None
        material_images = {node.image for node in mesh.data.materials[0].node_tree.nodes if node.type == "TEX_IMAGE"}
        assert second_color in material_images and second_normal in material_images
        assert first_color not in material_images and first_normal not in material_images

finally:
    remi.unregister()
assert not hasattr(bpy.types.Scene, "remi_texture")
print("REMI_TEXTURE_PROJECTION_REGRESSION_OK")
