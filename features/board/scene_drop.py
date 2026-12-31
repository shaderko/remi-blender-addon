"""Measure board assets in isolation and preview their bounds in the target 3D View."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import product
import math
from pathlib import Path

import bpy
from bpy.props import FloatProperty, FloatVectorProperty, StringProperty
from bpy_extras import view3d_utils
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector
import numpy as np

from . import native_assets
from .ui_metrics import ui_scale


@dataclass
class Target:
    area: bpy.types.Area
    region: bpy.types.Region
    location: Vector
    surface: str
    offset: Vector
    angle: float
    corners: list


def revision(asset):
    if asset is None or asset.hidden or asset.state != "READY" or not asset.artifact:
        return None
    return asset.kind, asset.artifact, asset.native_artifact


def _bounds(context, parts):
    """World bounds of all parts, including off-origin, rotated or parented meshes."""
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    low, high = np.full(3, np.inf), np.full(3, -np.inf)
    for part in parts:
        obj = part.evaluated_get(depsgraph)
        if obj.type == "MESH":
            if not obj.data.vertices:
                continue
            # A rotated local bounding box can be larger than the actual mesh.
            vertices = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
            obj.data.vertices.foreach_get("co", vertices.ravel())
        else:
            # Native Gaussian bounds include the splats' extent.
            vertices = np.asarray(obj.bound_box, dtype=np.float32)
        matrix = np.asarray(obj.matrix_world, dtype=np.float32)
        points = vertices @ matrix[:3, :3].T + matrix[:3, 3]
        low = np.minimum(low, points.min(axis=0))
        high = np.maximum(high, points.max(axis=0))
    if not np.isfinite([low, high]).all():
        raise ValueError("This asset has no measurable geometry")
    return Vector((high + low) / 2), Vector((high - low) / 2)


@lru_cache(maxsize=64)
def _measure(kind, path, stamp, unit_scale):
    """Keep only six numbers per file revision. Never link preview data to the user scene."""
    from .editing import import_working_mesh
    from ...blender.gaussian_splats import import_splats
    if kind == "IMAGE":
        image = bpy.data.images.load(path, check_existing=False)
        try:
            w, h = image.size
            if not w or not h:
                raise ValueError("The reference image could not be read")
            return Vector(), Vector((w, h, 0)) / (2 * max(w, h))
        finally:
            bpy.data.images.remove(image)
    context = bpy.context
    before = {name: set(getattr(bpy.data, name)) for name in (*native_assets.DATA, "pointclouds")}
    scene = bpy.data.scenes.new("Remi · placement bounds")
    try:
        scene.unit_settings.scale_length = unit_scale
        with context.temp_override(scene=scene, view_layer=scene.view_layers[0], collection=scene.collection):
            parts = [import_splats(context, path)] if kind == "SPLAT" else import_working_mesh(context, path)
            return _bounds(context, parts)
    finally:
        created = [item for name, old in before.items() for item in set(getattr(bpy.data, name)) - old]
        bpy.data.batch_remove(ids=[scene, *created])


def _pick(context, coord):
    region, view = context.region, context.region_data
    origin = view3d_utils.region_2d_to_origin_3d(region, view, coord)
    ray = view3d_utils.region_2d_to_vector_3d(region, view, coord)
    space = context.space_data
    hit, point, normal, _, obj, _ = context.scene.ray_cast(
        context.evaluated_depsgraph_get(), origin, ray,
        distance=space.clip_end * (1 if view.is_perspective else 2))
    if hit and obj.visible_get(view_layer=context.view_layer, viewport=space):
        if normal.dot(ray) > 0:
            normal.negate()
        return point, normal, obj.name

    # At the horizon or in a side view, place at the depth of the view pivot.
    limit = min(space.clip_end, 20 * view.view_distance) if view.is_perspective else 2 * space.clip_end
    if abs(ray.z) > 1e-4 and 0 < -origin.z / ray.z < limit:
        point = origin - ray * (origin.z / ray.z)
        point.z = 0
        return point, Vector((0, 0, 1)), "Ground"
    point = view3d_utils.region_2d_to_location_3d(region, view, coord, view.view_location)
    return point, Vector(), "View plane"


def _placement(context, drag, asset, coord, *, release):
    if "asset_bounds" not in drag or release:
        path = asset.mesh_source() if asset.kind == "MESH" else asset.artifact
        stat = Path(path).stat()
        stamp = stat.st_mtime_ns, stat.st_size
        if stamp != drag.get("file_stamp", stamp):
            raise ValueError("The source file changed during placement. Drag the card again.")
        drag["file_stamp"] = stamp
        drag["asset_bounds"] = _measure(asset.kind, path, stamp, context.scene.unit_settings.scale_length)
    center, half = drag["asset_bounds"]
    point, normal, surface = _pick(context, coord)
    corners = [Vector((x*half.x, y*half.y, z*half.z)) for x, y, z in product((-1, 1), repeat=3)]
    angle = math.radians(drag.get("placement_degrees", 0))
    rotation = Matrix.Rotation(angle, 3, "Z")
    if asset.kind == "IMAGE":
        corners = [context.region_data.view_rotation @ v for v in corners]
        destination = point
    else:
        # Rotate about the combined bounds centre. Keep the nearest rotated
        # corner on the hit plane, including when hovering a sloped surface.
        corners = [rotation @ v for v in corners]
        destination = point - normal * min(normal.dot(v) for v in corners)
    return Target(context.area, context.region, point, surface, destination - rotation @ center, angle,
                  [destination + v for v in corners])


def target(context, board, event):
    drag = board.card_drag
    asset = board.catalog.assets.get(drag["path"])
    if (event.ctrl or drag["move_only"] or context.mode != "OBJECT"
            or board.selected != {drag["path"]} or not drag.get("revision")
            or drag["revision"] != revision(asset)):
        return None
    x, y = event.mouse_x, event.mouse_y
    for area in context.window.screen.areas:
        if area.type != "VIEW_3D":
            continue
        # WINDOW can extend underneath the toolbar, sidebar and tool header.
        regions = [r for r in area.regions if r.width > 1 and r.height > 1
                   and r.x <= x < r.x+r.width and r.y <= y < r.y+r.height]
        if len(regions) != 1 or regions[0].type != "WINDOW":
            continue
        region = regions[0]
        with context.temp_override(area=area, region=region):
            if context.region_data is not None and not drag.get("placement_error"):
                try:
                    return _placement(context, drag, asset, (x-region.x, y-region.y),
                                      release=event.value == "RELEASE")
                except Exception as exc:
                    drag["placement_error"] = str(exc)
    return None


def clear(board):
    if board.card_drag:
        previous = board.card_drag.pop("placement", None)
        if previous is not None:
            try:
                previous.area.tag_redraw()
            except ReferenceError:  # The workspace was closed while dragging.
                pass


def preview(context, board, event):
    clear(board)
    placement = target(context, board, event)
    if placement is not None:
        board.card_drag["placement"] = placement
        placement.area.tag_redraw()


def rotate(context, board, event):
    drag = board.card_drag
    if not drag.get("placement") or drag["revision"][0] == "IMAGE":
        return
    step = 1 if event.shift else 15
    if event.type == "WHEELDOWNMOUSE":
        step = -step
    drag["placement_degrees"] = (drag.get("placement_degrees", 0) + step) % 360
    preview(context, board, event)


# Corner bits correspond to X, Y, Z. Each edge changes exactly one bit.
_EDGES = [(i, i+bit) for i in range(8) for bit in (4, 2, 1) if not i & bit]
_FACES = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1),
          (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
_TRIANGLES = [tri for a, b, c, d in _FACES for tri in ((a, b, c), (a, c, d))]


def draw(board):
    drag = board.card_drag
    placement = drag and drag.get("placement")
    if not placement or bpy.context.region != placement.region:
        return
    from .canvas import ACCENT, flat_shader
    blend, depth, mask = gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.depth_mask_get()
    try:
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_mask_set(False)
        gpu.state.depth_test_set("LESS_EQUAL")
        vertices = {"pos": placement.corners}
        fill = flat_shader()
        fill.bind()
        fill.uniform_float("color", (*ACCENT[:3], .07))
        batch_for_shader(fill, "TRIS", vertices, indices=_TRIANGLES).draw(fill)
        line = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        edges = batch_for_shader(line, "LINES", vertices, indices=_EDGES)
        line.bind()
        line.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        line.uniform_float("lineWidth", 2 * ui_scale())
        # Leave occluded edges faintly visible through scene geometry.
        for test, alpha in (("GREATER", .28), ("LESS_EQUAL", 1.0)):
            gpu.state.depth_test_set(test)
            line.uniform_float("color", (*ACCENT[:3], alpha))
            edges.draw(line)
    finally:
        gpu.state.blend_set(blend)
        gpu.state.depth_test_set(depth)
        gpu.state.depth_mask_set(mask)


def image_reference(context, asset):
    # The board's own image can be downscaled and evicted at any time.
    image = bpy.data.images.load(asset.artifact, check_existing=False)
    if not all(image.size):
        raise ValueError("The reference image could not be read")
    obj = bpy.data.objects.new(asset.label or Path(asset.artifact).stem, None)
    obj.empty_display_type = "IMAGE"
    obj.empty_display_size = 1.0
    obj.data = image
    obj.rotation_euler = context.region_data.view_rotation.to_euler()
    context.collection.objects.link(obj)
    return obj


class REMI_BOARD_OT_place_asset(bpy.types.Operator):
    bl_idname = "remi_board.place_asset"
    bl_label = "Place Board Asset"
    bl_options = {"INTERNAL", "UNDO"}

    asset_id: StringProperty()
    offset: FloatVectorProperty(size=3)
    angle: FloatProperty(subtype="ANGLE")

    def execute(self, context):
        from . import canvas, editing
        from ...blender.session_objects import SessionObjectStore
        board = canvas.BOARD
        if (board is None or board.scene != context.scene or not canvas.board_ready(context)
                or context.mode != "OBJECT" or context.region_data is None):
            return {"CANCELLED"}
        asset = board.catalog.assets.get(self.asset_id)
        if not revision(asset):
            return {"CANCELLED"}
        before = SessionObjectStore.dependency_snapshot()
        before["pointclouds"] = set(bpy.data.pointclouds)
        selected, active = list(context.selected_objects), context.view_layer.objects.active
        try:
            parts = canvas.import_asset(context, board, asset)
            # glTF can introduce parent empties. Transform each hierarchy once.
            created = set(context.scene.objects) - before["objects"]
            transform = Matrix.Translation(self.offset) @ Matrix.Rotation(self.angle, 4, "Z")
            context.view_layer.update()
            for obj in created:
                if obj.parent not in created:
                    obj.matrix_world = transform @ obj.matrix_world
                if context.space_data.local_view:
                    obj.local_view_set(context.space_data, True)
            canvas.select_import(context, parts)
        except Exception as exc:
            editing._discard_import(before)
            for obj in selected:
                obj.select_set(True)
            context.view_layer.objects.active = active
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}
