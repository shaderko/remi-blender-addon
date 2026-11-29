"""Per-card Cloud positions: one-card deltas, revisions, release-only commits."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bpy

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("remi", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
remi = importlib.util.module_from_spec(spec)
sys.modules["remi"] = remi
spec.loader.exec_module(remi)

from remi.features.board.assets import Asset, Catalog
from remi.features.cloud import board_sync as adapter

board = SimpleNamespace(
    catalog=Catalog(), order=[], positions={}, scales={}, dirty_previews=set(),
    dragging_positions=set(),
    navigating=lambda: False,
    forget=lambda key: (board.positions.pop(key, None), board.catalog.assets.pop(key, None)),
    unload_preview=lambda key: None, release_texture=lambda key: None,
    place_asset=lambda key, parent="": board.positions.setdefault(key, [0.0, 0.0]),
)
asset = Asset("local-card", "MESH", title="Mesh")
board.catalog.assets[asset.id] = asset
board.order.append(asset.id)
sync = adapter.BoardSync(board)
value = {
    "base_url": "https://fixture.test/api/v1", "user_id": "u", "project_id": "p",
    "revision": 1, "ready": True,
}
sync.scope = adapter.scope(value)
card = "shared-card"
asset.settings["cloud"] = {"scope": sync.scope, "card_id": card, "input": True, "job": False}
local = asset.id

# One remote card arrives with its revision.
sync.apply(bpy.context, {
    "revision": 1,
    "snapshot": {
        "assets": [{"id": card, "title": "Mesh", "file": {"id": "f", "kind": "mesh", "sha256": "a" * 64}}],
        "cards": {card: {"x": 10, "y": 20, "revision": 5}},
        "inputs": [],
    },
})
assert board.positions[local] == adapter.local_position({"x": 10, "y": 20})
assert sync.revisions[card] == 5
board.scales[local] = 0.65

# A local move is queued even while metadata refresh says ready=False.
board.positions[local] = adapter.local_position({"x": 30, "y": 40})
not_ready = {**value, "ready": False}
commands = []
with patch.object(adapter, "current", return_value=not_ready), \
     patch.object(sync, "command", side_effect=lambda *a, **k: commands.append((a, k)) or "cmd-1"):
    sync.collect(bpy.context)
assert commands, "release edit was dropped while the worker was refreshing"
sent = commands[0][1]["cards"][card]
assert sent == {"x": 30, "y": 40, "baseRevision": 5}, sent
assert sync.dirty[card]["cid"] == "cmd-1"

# A stale full snapshot cannot overwrite the dirty card or its local scale.
sync.apply(bpy.context, {
    "revision": 2,
    "snapshot": {
        "assets": [{"id": card, "title": "Mesh", "file": {"id": "f", "kind": "mesh", "sha256": "a" * 64}}],
        "cards": {card: {"x": 10, "y": 20, "revision": 5}},
        "inputs": [],
    },
})
assert board.positions[local] == adapter.local_position({"x": 30, "y": 40})
assert board.scales[local] == 0.65

# The PATCH receipt clears dirtiness and installs the committed revision.
sync.apply(bpy.context, {
    "revision": 3,
    "receipts": ["cmd-1"],
    "positions": {"cmd-1": {
        "cards": {card: {"x": 30, "y": 40, "revision": 6}},
        "applied": [card], "rejected": [], "deleted": [],
    }},
    "snapshot": {
        "assets": [{"id": card, "title": "Mesh", "file": {"id": "f", "kind": "mesh", "sha256": "a" * 64}}],
        "cards": {card: {"x": 30, "y": 40, "revision": 6}},
        "inputs": [],
    },
})
assert card not in sync.dirty
assert sync.revisions[card] == 6

# Ephemeral frames are per-card, carry their base revision, and are ignored when stale.
live = []
with patch.object(adapter, "current", return_value=value), \
     patch.object(adapter.runtime, "workspace_live", side_effect=lambda payload: live.append(payload)):
    sync.live_move(bpy.context, [local])
    assert len(live) == 1 and live[0]["active"] is True
    assert list(live[0]["cards"]) == [card]
    assert live[0]["cards"][card]["baseRevision"] == 6
    sync.end_live([local])
    assert len(live) == 2 and live[1]["active"] is False
    assert live[1]["cards"][card]["baseRevision"] == 6
    sync.end_live([local])
    assert len(live) == 2, "a second release frame overwrote the final preview"
sync.apply_cards({card: {"x": 1, "y": 2, "baseRevision": 4}}, ephemeral=True)
assert board.positions[local] == adapter.local_position({"x": 30, "y": 40})
sync.apply_cards({card: {"x": 30, "y": 41, "baseRevision": 6}}, ephemeral=True)
assert board.positions[local] == adapter.local_position({"x": 30, "y": 41})
sync.apply_cards({card: {"x": 50, "y": 60, "revision": 6}}, ephemeral=False)
assert board.positions[local] == adapter.local_position({"x": 30, "y": 41}), "an older committed delta was applied"
sync.apply_cards({card: {"x": 50, "y": 60, "revision": 7}}, ephemeral=False)
assert board.positions[local] == adapter.local_position({"x": 50, "y": 60})
assert board.scales[local] == 0.65

# A texture drag never commits its intermediate/drop position. Only the
# restored origin is sent after release.
board.dragging_positions.add(local)
board.positions[local] = adapter.local_position({"x": 90, "y": 90})
commands = []
with patch.object(adapter, "current", return_value=value), \
     patch.object(sync, "command", side_effect=lambda *a, **k: commands.append((a, k)) or "cmd-2"):
    sync.collect(bpy.context)
assert not commands, "a live drag leaked into the durable position outbox"
board.dragging_positions.clear()
board.positions[local] = [0.0, 100.0]
with patch.object(adapter, "current", return_value=value), \
     patch.object(sync, "command", side_effect=lambda *a, **k: commands.append((a, k)) or "cmd-3"):
    sync.collect(bpy.context)
assert commands and commands[-1][1]["cards"][card]["x"] == 0.0
assert commands[-1][1]["cards"][card]["y"] == adapter.web_position([0, 100])["y"]
assert commands[-1][1]["cards"][card]["baseRevision"] == 7

print("REMI_BOARD_CLOUD_DELTA_OK: revisions, stale guard, scale preservation, live base revisions, release-only commits")
