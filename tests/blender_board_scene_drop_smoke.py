"""Drag real cards across Blender regions with --factory-startup --enable-event-simulate."""

import importlib
import os
from pathlib import Path
import tempfile
import traceback

import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Euler, Vector
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path(tempfile.mkdtemp(prefix="remi-scene-drop-"))
os.environ["REMI_BOARD_LAYOUT"] = str(OUTPUT / "layout.json")
if os.environ.get("REMI_SCENE_DROP_INSTALLED"):
    package = "bl_ext.user_default.remi"
    assert bpy.ops.preferences.addon_enable(module=package) == {"FINISHED"}
else:
    package = "remi"
    exec((ROOT / "tests" / "blender_checkout_bootstrap.py").read_text())
    import remi
    remi.register()
canvas = importlib.import_module(package + ".features.board.canvas")
native_assets = importlib.import_module(package + ".features.board.native_assets")
splats = importlib.import_module(package + ".integrations.triposplat.splat_data")
window = bpy.context.window


def event(kind, value, point, **kw):
    window.event_simulate(type=kind, value=value, x=int(point[0]), y=int(point[1]), **kw)


def move(point):
    event("MOUSEMOVE", "NOTHING", point)


def drag(key, point, **kw):
    board = canvas.BOARD
    region = canvas.window_region(canvas.board_area(board))
    x, y, w, h = board.card_rect(key)
    start = Vector((region.x, region.y)) + Vector((x+w/2, y+h/2))*canvas.ui_scale()
    move(start)
    event("LEFTMOUSE", "PRESS", start, **kw)
    move(start + Vector((36, 8)))
    move(point)


def release(point):
    event("LEFTMOUSE", "RELEASE", point)


def imports(key):
    return [obj for obj in window.scene.objects if obj.get(canvas.OBJECT_ASSET_KEY) == key]


def check_mesh(point):
    objects = list(bpy.context.selected_objects)
    assert len(objects) == 2, objects
    assert all(obj.get(canvas.OBJECT_ASSET_KEY) == "mesh" for obj in objects)
    assert all(len(obj.data.polygons[0].vertices) == 4 for obj in objects)
    assert abs((objects[0].location-objects[1].location).length - .6) < 1e-4
    center = (objects[0].location + objects[1].location) / 2
    assert (center - point - Vector((0, 0, .2))).length < 1e-4, (center, point)


def check_box(target, parts):
    """Compare geometry and preview along each of the box's own axes."""
    bpy.context.view_layer.update()
    points = [obj.matrix_world @ Vector(v.co if obj.type == "MESH" else v)
              for obj in parts for v in (obj.data.vertices if obj.type == "MESH" else obj.bound_box)]
    axes = np.array([(target.corners[i] - target.corners[0]).normalized() for i in (4, 2, 1)])
    for bound in (np.min, np.max):
        assert np.allclose(bound(target.corners @ axes.T, axis=0), bound(points @ axes.T, axis=0),
                           atol=1e-5), target


def check_rotation(target, degrees):
    edge = (target.corners[4] - target.corners[0]).normalized()
    angle = np.deg2rad(degrees)
    assert np.allclose(edge, (np.cos(angle), np.sin(angle), 0), atol=1e-5), edge


def check_pixels(target):
    capture = OUTPUT / "perspective.png"
    bpy.ops.screen.screenshot(filepath=str(capture))
    image = bpy.data.images.load(str(capture), check_existing=False)
    try:
        pixels = np.array(image.pixels).reshape(image.size[1], image.size[0], 4)
        region = target.region
        view = target.area.spaces.active.region_3d
        for corner in target.corners:
            x, y = location_3d_to_region_2d(region, view, corner)
            x, y = int(x+region.x), int(y+region.y)
            rgb = pixels[y-4:y+5, x-4:x+5, :3]
            assert np.any(rgb[:, :, 0] > rgb[:, :, 2] + .3), (x, y, corner)
    finally:
        bpy.data.images.remove(image)


def run():
    window.scene.remi_image.output = str(OUTPUT / "images")
    window.scene.remi_generation.output = str(OUTPUT / "models")
    preview = OUTPUT / "reference.png"
    image = bpy.data.images.new("Reference", 800, 400)
    image.generated_color = (.16, .64, .8, 1)
    image.filepath_raw, image.file_format = str(preview), "PNG"
    image.save()
    bpy.data.images.remove(image)
    parts = []
    for x in (4.0, 4.6):
        bpy.ops.mesh.primitive_cube_add(size=.4, location=(x, 2, 3))
        parts.append(bpy.context.object)
    mesh = native_assets.write(bpy.context, parts, OUTPUT / "parts.blend")
    for obj in parts:
        bpy.data.objects.remove(obj, do_unlink=True)
    glb = OUTPUT / "part.glb"
    bpy.ops.mesh.primitive_cylinder_add(radius=.75, depth=2, rotation=(.2, .4, .6))
    cylinder = bpy.context.object
    cylinder.scale = (.9, .55, 1)
    parent = bpy.data.objects.new("GLB parent", None)
    window.scene.collection.objects.link(parent)
    parent.location = (1, 2, 3)
    cylinder.parent = parent
    parent.select_set(True)
    assert bpy.ops.export_scene.gltf(filepath=str(glb), use_selection=True) == {"FINISHED"}
    bpy.data.objects.remove(cylinder, do_unlink=True)
    bpy.data.objects.remove(parent, do_unlink=True)
    splat = OUTPUT / "splat.npz"
    splats.save(splat, dict(positions=np.array([[3, 5, 6], [3, 5, 7]]),
                            scales=np.full((2, 3), .05), rotations=np.tile([1, 0, 0, 0], (2, 1)),
                            opacities=np.ones(2), sh_dc=np.zeros((2, 3))))
    initial = set(window.scene.objects)
    bpy.context.view_layer.objects.active = window.scene.objects["Cube"]
    bpy.context.active_object.select_set(True)
    bpy.ops.remi_board.open()
    for _ in range(60):
        if canvas.BOARD is not None:
            break
        yield
    board = canvas.BOARD
    assert board is not None
    view_area = next(a for a in window.screen.areas if a.type == "VIEW_3D")
    region = canvas.window_region(view_area)
    view = view_area.spaces.active.region_3d
    view.view_perspective = "ORTHO"
    view.view_rotation = (1, 0, 0, 0)
    view.view_distance = 10
    view.view_location = (0, 0, 0)
    board.zoom, board.pan = .5, [88, 190]
    ply = OUTPUT / "tetra.ply"
    ply.write_text("ply\nformat ascii 1.0\nelement vertex 4\nproperty float x\nproperty float y\nproperty float z\n"
                   "element face 4\nproperty list uchar int vertex_indices\nend_header\n"
                   "-1 -1 0\n1 -1 0\n0 1 0\n0 0 1.5\n3 0 2 1\n3 0 1 3\n3 1 2 3\n3 2 0 3\n")
    cards = [canvas.Asset("mesh", "MESH", artifact=str(OUTPUT / "parts.glb"), native_artifact=str(mesh)),
             canvas.Asset("splat", "SPLAT", artifact=str(splat)),
             canvas.Asset("image", "IMAGE", artifact=str(preview)),
             canvas.Asset("glb", "MESH", artifact=str(glb)),
             canvas.Asset("ply", "MESH", artifact=str(ply))]
    for i, card in enumerate(cards):
        card.preview, card.preview_view = str(preview), [0, 20]
        board.catalog.assets[card.id] = card
        board.order.append(card.id)
        board.positions[card.id] = [(i % 3)*330, (i // 3)*360]
    original = {key: pos[:] for key, pos in board.positions.items()}
    canvas.save_layout(bpy.context)
    yield
    bpy.ops.ed.undo_push(message="Before placement")
    def screen(x, y):
        return Vector((region.x, region.y)) + location_3d_to_region_2d(region, view, Vector((x, y, 0)))

    top, ground = screen(.3, .2), screen(2.4, -1.5)
    drag("mesh", top)
    yield
    yield
    assert board.positions == original and set(window.scene.objects) == initial
    assert bpy.context.active_object.name == "Cube" and bpy.context.selected_objects == [bpy.context.active_object]
    assert not board.card_drag.get("placement_error"), board.card_drag
    target = board.card_drag["placement"]
    assert target.surface == "Cube" and abs(target.location.z - 1) < 1e-4, target
    assert np.allclose(np.ptp(target.corners, axis=0), (1, .4, .4), atol=1e-5)
    assert np.isclose(min(v.z for v in target.corners), 1)
    bpy.ops.screen.screenshot(filepath=str(OUTPUT / "hover.png"))
    event("WHEELDOWNMOUSE", "PRESS", top)
    yield
    check_rotation(board.card_drag["placement"], -15)
    move(ground)
    yield
    assert board.card_drag["placement"].surface == "Ground"
    check_rotation(board.card_drag["placement"], -15)
    event("ESC", "PRESS", ground)
    yield
    assert board.card_drag is None and board.positions == original
    assert set(window.scene.objects) == initial
    drag("mesh", top, ctrl=True)
    release(top)
    yield
    assert board.positions == original and set(window.scene.objects) == initial
    drag("mesh", top)
    yield
    check_rotation(board.card_drag["placement"], 0)
    event("WHEELUPMOUSE", "PRESS", top)
    event("WHEELDOWNMOUSE", "PRESS", top, shift=True)
    yield
    target = board.card_drag["placement"]
    check_rotation(target, 14)
    assert board.zoom == .5 and view.view_distance == 10
    assert set(window.scene.objects) == initial
    release(top)
    yield
    check_mesh(target.location)
    check_box(target, imports("mesh"))
    assert board.positions == original and board.card_drag is None
    first = {obj: obj.location.copy() for obj in imports("mesh")}
    drag("mesh", ground)
    yield
    point = board.card_drag["placement"].location
    release(ground)
    yield
    check_mesh(point)
    assert len(imports("mesh")) == 4 and all(obj.location == pos for obj, pos in first.items())
    assert view.view_distance == 10 and view.view_location.length == 0
    drag("image", ground)
    yield
    point = board.card_drag["placement"].location
    release(ground)
    yield
    ref, = imports("image")
    board.release_texture("image")
    assert ref.empty_display_type == "IMAGE" and tuple(ref.data.size) == (800, 400)
    assert (ref.location - point).length < 1e-5
    drag("splat", top)
    yield
    event("WHEELDOWNMOUSE", "PRESS", top)
    yield
    target = board.card_drag["placement"]
    check_rotation(target, -15)
    point = target.location
    release(top)
    yield
    cloud, = imports("splat")
    check_box(target, [cloud])
    assert cloud.type == "POINTCLOUD" and ((cloud.matrix_world @ Vector((3, 5, 6))).xy - point.xy).length < 1e-4
    assert abs(cloud.location.z + 6 - point.z) < .3
    with bpy.context.temp_override(area=view_area, region=region):
        bpy.ops.ed.undo()
    yield
    assert not imports("splat") and len(imports("image")) == 1 and len(imports("mesh")) == 4
    view_area = next(a for a in window.screen.areas if a.type == "VIEW_3D")
    region = canvas.window_region(view_area)
    view = view_area.spaces.active.region_3d
    view.view_rotation = Euler((1.05, 0, .5)).to_quaternion()
    view.view_perspective = "PERSP"
    view.view_distance = 8
    yield
    ground = screen(-2.3, .25)
    before = set(bpy.data.objects), set(bpy.data.scenes), set(bpy.context.selected_objects)
    drag("glb", ground)
    yield
    event("WHEELDOWNMOUSE", "PRESS", ground)
    event("WHEELDOWNMOUSE", "PRESS", ground)
    yield
    # Present the new frame before reading Blender's front buffer.
    view_area.tag_redraw()
    yield
    assert not board.card_drag.get("placement_error"), board.card_drag
    target = board.card_drag["placement"]
    check_rotation(target, -30)
    assert target.surface == "Ground"
    assert before == (set(bpy.data.objects), set(bpy.data.scenes), set(bpy.context.selected_objects))
    check_pixels(target)
    release(ground)
    yield
    check_box(target, imports("glb"))
    assert board.positions == original
    # Leaving the 3D view for the Outliner must clear the box and cancel.
    outliner = next(a for a in window.screen.areas if a.type == "OUTLINER")
    outside = outliner.x+60, outliner.y+40
    drag("mesh", ground)
    yield
    assert board.card_drag.get("placement")
    move(outside)
    yield
    assert "placement" not in board.card_drag
    release(outside)
    yield
    assert board.card_drag is None and len(imports("mesh")) == 4
    drag("ply", ground)
    yield
    target = board.card_drag["placement"]
    assert not imports("ply") and np.allclose(np.ptp(target.corners, axis=0), (2, 2, 1.5))
    release(ground)
    yield
    check_box(target, imports("ply"))
    drag("mesh", ground)
    yield
    event("RIGHTMOUSE", "PRESS", ground)
    release(ground)
    yield
    assert not board.card_drag and len(imports("mesh")) == 4
    assert board.positions == original
    print("REMI_BOARD_SCENE_DROP_SMOKE_OK", OUTPUT, flush=True)


steps = run()
def tick():
    try:
        next(steps)
        return .35
    except StopIteration:
        bpy.ops.wm.quit_blender()
    except Exception:
        traceback.print_exc()
        print("SCENE_DROP_FAILED", OUTPUT, flush=True)
        bpy.ops.screen.screenshot(filepath=str(OUTPUT / "failed.png"))
        os._exit(1)


bpy.app.timers.register(tick, first_interval=.5)
