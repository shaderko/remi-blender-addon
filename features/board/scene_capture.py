"""Render the Blender view into a regular image on the current Remi board."""

from pathlib import Path
from tempfile import TemporaryDirectory
import time

import bpy
import gpu
import numpy as np
from bpy.types import Operator

from . import canvas, editing
from .organization import place_in_view

SHORTCUT = "Alt Shift C"
_keymap = None


def active_board(context):
    board = canvas.BOARD
    if (board is not None and context.window is not None
            and context.window.as_pointer() == board.window
            and editing.source_scene(context.scene) == board.scene
            and canvas.board_ready(context, fast=True)):
        return board
    return None


def render_view(context, path):
    space, region, view = context.space_data, context.region, context.region_data
    scene = context.scene
    camera = (space.camera or scene.camera) if view.view_perspective == "CAMERA" else None
    if camera and camera.type == "CAMERA":
        settings = scene.render
        width = settings.resolution_x * settings.pixel_aspect_x
        height = settings.resolution_y * settings.pixel_aspect_y
    else:
        width, height = region.width, region.height
    scale = min(1.0, 2048 / max(width, height))
    width, height = max(1, round(width * scale)), max(1, round(height * scale))

    if camera and camera.type == "CAMERA":
        depsgraph = context.evaluated_depsgraph_get()
        camera = camera.evaluated_get(depsgraph)
        view_matrix = camera.matrix_world.normalized().inverted()
        projection = camera.calc_matrix_camera(depsgraph, x=width, y=height)
    else:
        view_matrix, projection = view.view_matrix.copy(), view.window_matrix.copy()

    overlays, gizmos = space.overlay.show_overlays, space.show_gizmo
    viewport, blend = gpu.state.viewport_get(), gpu.state.blend_get()
    offscreen = gpu.types.GPUOffScreen(width, height)
    try:
        space.overlay.show_overlays = False
        space.show_gizmo = False
        offscreen.draw_view3d(scene, context.view_layer, space, region, view_matrix, projection,
                              do_color_management=True, draw_background=True)
        with offscreen.bind():
            rgba = gpu.state.active_framebuffer_get().read_color(0, 0, width, height, 4, 0, "UBYTE")
            rgba.dimensions = width * height * 4
            pixels = np.asarray(rgba, dtype=np.float32) / 255.0
    finally:
        space.overlay.show_overlays = overlays
        space.show_gizmo = gizmos
        offscreen.free()
        gpu.state.viewport_set(*viewport)
        gpu.state.blend_set(blend)

    image = bpy.data.images.new("Remi scene capture", width, height, alpha=False)
    try:
        image.pixels.foreach_set(pixels)
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        bpy.data.images.remove(image)


class REMI_BOARD_OT_capture_scene(Operator):
    bl_idname = "remi_board.capture_scene"
    bl_label = "Capture Scene to Board"
    bl_description = f"Add the current camera or viewport as an image on the Remi board ({SHORTCUT})"

    @classmethod
    def poll(cls, context):
        return (context.area is not None and context.area.type == "VIEW_3D"
                and active_board(context) is not None)

    def execute(self, context):
        board = active_board(context)
        region = (context.region if context.region and context.region.type == "WINDOW"
                  else canvas.window_region(context.area))
        if board is None or region is None or not min(region.width, region.height):
            return {"CANCELLED"}
        if not canvas.board_ready(context):
            return {"CANCELLED"}
        catalog = board.catalog
        try:
            with TemporaryDirectory(prefix="remi-scene-") as directory:
                filename = "Scene " + time.strftime("%Y-%m-%d %H-%M-%S") + ".png"
                path = Path(directory) / filename
                with context.temp_override(region=region):
                    if context.region_data is None:
                        raise RuntimeError("The viewport is not ready to capture")
                    render_view(context, path)
                with context.temp_override(scene=board.scene, view_layer=board.view_layer):
                    if board is not canvas.BOARD or board.catalog is not catalog:
                        return {"CANCELLED"}
                    target = canvas.import_image_file(context, path)
                    if target is None:
                        raise OSError("Could not save the capture to the board")
                    asset = board.add_image(target, target.stem, consume_pending=False)
                    place_in_view(board, asset.id)
                    board.selected = {asset.id}
                    board.group_selected.clear()
                    canvas.store_selection(context, board.selected)
                    canvas.gallery.invalidate()
                    canvas.save_layout(context)
        except (OSError, RuntimeError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        area = canvas.board_area(board)
        if area is not None:
            area.tag_redraw()
        self.report({"INFO"}, "Scene added to the Remi board")
        return {"FINISHED"}


def draw_capture(self, context):
    if active_board(context) is not None:
        self.layout.operator(
            REMI_BOARD_OT_capture_scene.bl_idname, text=f"Capture ({SHORTCUT})", icon="RENDER_STILL",
        )


def register():
    global _keymap
    bpy.utils.register_class(REMI_BOARD_OT_capture_scene)
    bpy.types.VIEW3D_HT_header.append(draw_capture)
    configuration = bpy.context.window_manager.keyconfigs.addon
    if configuration is not None:
        keymap = configuration.keymaps.new(name="3D View", space_type="VIEW_3D")
        item = keymap.keymap_items.new(REMI_BOARD_OT_capture_scene.bl_idname, "C", "PRESS",
                                      alt=True, shift=True, repeat=False)
        _keymap = keymap, item


def unregister():
    global _keymap
    if _keymap is not None:
        keymap, item = _keymap
        keymap.keymap_items.remove(item)
        _keymap = None
    bpy.types.VIEW3D_HT_header.remove(draw_capture)
    bpy.utils.unregister_class(REMI_BOARD_OT_capture_scene)
