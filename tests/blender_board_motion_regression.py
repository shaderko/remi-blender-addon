"""Clock and redraw regressions, without GPU work, inference or a live project."""

from contextlib import ExitStack
import runpy
from pathlib import Path
from unittest.mock import Mock, patch

import bpy

runpy.run_path(str(Path(__file__).with_name("blender_checkout_bootstrap.py")))

import remi
from remi.features.board import canvas, motion
from remi.features.board.assets import Asset
from remi.features.cloud import board_sync


def exercise():
    with bpy.context.temp_override(area=bpy.context.screen.areas[0]):
        board = canvas.Board(bpy.context)
    canvas.BOARD = board
    board.pan = [100, 200]
    board.positions["parent"] = [0, 0]
    board.order.append("parent")
    board.catalog.assets["parent"] = Asset("parent", "IMAGE")
    board.next_service = float("inf")
    effects = board.motion
    effects.restoring = False
    area, region = Mock(), Mock()
    with ExitStack() as stack:
        for name in ("gpu", "draw_rect", "draw_grid", "draw_selection_strip", "draw_curve",
                     "draw_composer", "draw_text", "draw_image", "draw_rects", "clip_text"):
            stack.enter_context(patch.object(canvas, name))
        stack.enter_context(patch.object(canvas.toolbar, "draw"))
        stack.enter_context(patch.object(canvas, "board_area", return_value=area))
        stack.enter_context(patch.object(canvas, "window_region", return_value=region))
        prepare = stack.enter_context(patch.object(board, "prepare_preview", return_value=False))
        sync = stack.enter_context(patch.object(board_sync, "tick"))
        clock = stack.enter_context(patch.object(motion.time, "monotonic", return_value=10.))
        field = stack.enter_context(patch.object(motion, "draw_field"))

        def draw(t):
            clock.return_value = t
            canvas._draw_board(board, *board.region, *board.region)

        # Idle ticks leave the board alone. Extra frames skip cloud and preview work.
        draw(10.)
        assert canvas.board_tick() == .1
        area.tag_redraw.assert_not_called()
        region.tag_redraw.assert_not_called()
        result = board.derive("parent", "SPLAT", "GENERATE_3D", {}, "Source")
        draw(10.03)
        field.assert_not_called()
        assert canvas.board_tick() == 1/30
        region.tag_redraw.assert_called_once()
        assert sync.call_count == prepare.call_count == 1
        draw(10.5)
        assert field.call_args.args[5] == (0., .5)
        result.state, result.progress = "RUNNING", .7
        draw(11.1)
        assert effects.active and not effects.fast
        assert 0 < effects.working[result.id].fill <= result.progress == .7
        assert canvas.board_tick() == .1

        # A visible card may request another frame. An off-screen card may not.
        board.pan[0] -= 4000
        draw(11.2)
        assert not effects.active and not effects.fast
        board.pan[0] += 4000
        field.reset_mock()
        board.orbit_drag = {"path": "parent"}
        draw(11.3)
        board.orbit_drag = None
        board.pan_drag = {}
        draw(11.4)
        board.pan_drag = None
        bpy.context.preferences.view.use_reduce_motion = True
        draw(11.5)
        field.assert_not_called()
        assert not effects.active and not effects.fast
        bpy.context.preferences.view.use_reduce_motion = False
        draw(11.6)
        result.state = "READY"
        draw(11.7)
        assert not effects.fast and not effects.active, "No redraw loop while waiting for texture"
        board.texture = lambda key: (object(), 224, 224, False) if key == result.id else None
        draw(12.)
        assert effects.fast and canvas.draw_image.call_args.kwargs == {"entrance": 0., "generated": True}
        draw(12.7)
        assert not effects.fast and not effects.active and not effects.reveals
        assert canvas.draw_image.call_args.kwargs["entrance"] == 1.
        area.tag_redraw.reset_mock()
        region.tag_redraw.reset_mock()
        assert canvas.board_tick() == .1
        area.tag_redraw.assert_not_called()
        region.tag_redraw.assert_not_called()

        key = board.add_pending("Image")
        draw(13.)
        board.drop_oldest_pending()
        assert all(key not in mapping for mapping in (effects.arrivals, effects.reveals, effects.working))
        result.state = "SYNCING"
        result.settings["cloud"] = {"download_pending": True}
        draw(13.2)
        assert field.call_args.args[6] == 1
        result.state = "ERROR"
        draw(13.3)
        assert not effects.working and not effects.reveals and not effects.fast
        assert not board.loaded_previews


remi.register()
view = bpy.context.preferences.view
reduced = view.use_reduce_motion
try:
    view.use_reduce_motion = False
    exercise()
finally:
    view.use_reduce_motion = reduced
    canvas.BOARD = None
    remi.unregister()
print("REMI_BOARD_MOTION_OK")
