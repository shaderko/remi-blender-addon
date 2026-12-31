"""Generated cards spawn in the current board view, not below the layout."""

import importlib.util
import sys
import types
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[1]
if "remi" not in sys.modules:
    spec = importlib.util.spec_from_file_location(
        "remi", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["remi"] = module
    spec.loader.exec_module(module)

from remi.features.board import canvas
from remi.features.board.assets import Catalog
from remi.features.board.organization import Organization

REGION = (1440, 810)


def make_board(*, zoom=0.8, pan=(120.0, 620.0)):
    board = types.SimpleNamespace(
        counter=0,
        positions={},
        scales={},
        order=[],
        selected=set(),
        pending=[],
        motion=canvas.motion.Motion(),
        region=REGION,
        zoom=zoom,
        pan=list(pan),
        bar_rect=(80.0, 0.0, 1280.0, 120.0),
        catalog=Catalog(),
        organization=Organization(),
        group_selected=set(),
    )
    for name in ("add_pending_card", "add_pending", "scale_of", "card_rect"):
        setattr(board, name, types.MethodType(getattr(canvas.Board, name), board))
    return board


def assert_visible(board, key):
    x, y, w, h = board.card_rect(key)
    assert 80 <= x and x + w <= board.region[0] - 24, (key, x, w, board.region)
    assert 150 <= y and y + h <= board.region[1] - 28, (key, y, h, board.region)


def overlaps(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and ax + aw > bx and ay < by + bh and ay + ah > by


# Existing cards may be far outside the current view; the new card must not
# inherit that lower-left position.
board = make_board(pan=(-9000.0, 7000.0))
board.positions["old"] = [0.0, 0.0]
board.scales["old"] = 1.0
board.order.append("old")
old_rect = board.card_rect("old")
key = board.add_pending_card()
assert key == "pending:0"
assert key in board.positions and key in board.order
assert key in board.motion.arrivals
assert_visible(board, key)
assert not overlaps(old_rect, board.card_rect(key))

# add_pending keeps the queue entry while placing the placeholder in view.
key = board.add_pending("A concept image")
assert board.pending[-1]["key"] == key and board.pending[-1]["prompt"] == "A concept image"
assert_visible(board, key)

# Several placeholders stack around the view centre without leaving it.
for _ in range(2):
    key = board.add_pending_card()
    assert_visible(board, key)
    for other in board.order:
        if other != key:
            assert not overlaps(board.card_rect(key), board.card_rect(other)), (key, other)

# A zoomed-in view still receives a fully visible card.
board = make_board(zoom=3.0, pan=(-2400.0, 1800.0))
key = board.add_pending_card()
assert_visible(board, key)

canvas.BOARD = None
print("REMI_BOARD_PENDING_PLACEMENT_REGRESSION_OK", flush=True)
