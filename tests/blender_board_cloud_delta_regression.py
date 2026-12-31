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
assert board.positions[local] == adapter.local_position({"x": 30, "y": 40})
assert sync.previews[local][0] == adapter.local_position({"x": 30, "y": 41})
sync.apply_cards({card: {"x": 50, "y": 60, "revision": 6}}, ephemeral=False)
assert board.positions[local] == adapter.local_position({"x": 30, "y": 40})
assert sync.previews[local][0] == adapter.local_position({"x": 30, "y": 41}), "an older committed delta was applied"
sync.apply_cards({card: {"x": 50, "y": 60, "revision": 7}}, ephemeral=False)
assert board.positions[local] == adapter.local_position({"x": 50, "y": 60})
assert board.scales[local] == 0.65
assert local not in sync.previews
# Download progress may republish a snapshot captured before this move.
sync.apply(bpy.context, {
    "revision": 4,
    "snapshot": {
        "assets": [{"id":card,"title":"Mesh","file":{"id":"f","kind":"mesh","sha256":"a"*64}}],
        "cards":{card:{"x":30,"y":40,"revision":6}}, "inputs":[],
    },
})
assert board.positions[local] == adapter.local_position({"x": 50, "y": 60})
assert sync.revisions[card] == 7
sync.apply_cards({card: {"x": 91, "y": 99,"baseRevision":7}},ephemeral=True)
with patch.object(adapter,"current",return_value=value), patch.object(sync,"command") as command:
    sync.collect(bpy.context)
    command.assert_not_called()
with patch.object(adapter.time,"monotonic",return_value=10**12), patch.object(adapter.runtime,"workspace_moves",return_value={}):
    assert not sync.apply_moves()
    assert not sync.previews

# A texture drag never commits its intermediate/drop position. Only the
# restored origin is sent after release.
board.dragging_positions.add(local)
board.positions[local] = adapter.local_position({"x": 90, "y": 90})
commands = []
with patch.object(adapter, "current", return_value=value), \
     patch.object(sync, "command", side_effect=lambda *a, **k: commands.append((a, k)) or "cmd-2"):
    sync.collect(bpy.context)
assert not commands, "a live drag leaked into the durable position outbox"
live.clear()
sync.live_at=0
with patch.object(adapter, "current", return_value=value), \
     patch.object(adapter.runtime, "workspace_live", side_effect=lambda payload: live.append(payload)):
    sync.live_move(bpy.context, [local])
    board.texture_drop={"source":local,"target":"mesh"}
    board.positions[local]=[1234.0,1234.0]
    sync.live_move(bpy.context, [local])
    sync.live_move(bpy.context, [local])
    board.positions[local]=adapter.local_position({"x":50,"y":60})
    board.dragging_positions.clear()
    board.texture_drop=None
    sync.end_live([local])
assert len(live)==2 and not live[-1]["active"]
assert live[-1]["cards"][card]=={"x":50,"y":60,"baseRevision":7}
with patch.object(adapter,"current",return_value=value), patch.object(sync,"command") as command:
    sync.collect(bpy.context)
    command.assert_not_called()

# Group drops use a single durable request, even with fractional web positions.
other=Asset("local-other","MESH",title="Other")
board.catalog.assets[other.id]=other
other.settings["cloud"]={"scope":sync.scope,"card_id":"other","input":True,"job":False}
sync.apply_cards({"other":{"x":0.123456789,"y":12.987654321,"revision":3}})
with patch.object(adapter,"current",return_value=value), patch.object(sync,"command",return_value="cmd-3") as command:
    sync.collect(bpy.context)
    command.assert_not_called()
    board.positions[local]=[0.0,100.0]
    board.positions[other.id]=[300.0,100.0]
    sync.collect(bpy.context)
    command.assert_called_once()
    points=command.call_args.kwargs["cards"]
    assert points[card]=={**adapter.web_position([0,100]),"baseRevision":7}
    assert points["other"]=={**adapter.web_position([300,100]),"baseRevision":3}
    assert not command.call_args.kwargs["only_missing"]
    assert set(sync.pending["cmd-3"]["entries"])=={card,"other"}
print("REMI_BOARD_CLOUD_DELTA_OK: previews, expiry, stale snapshots, texture cancellation, group release")

# Exercise the real Blender enum callback and disk outbox with the worker
# deliberately paused. Neither snapshot nor live previews can use the old team.
from tempfile import TemporaryDirectory
import json
import os
from remi.features.board import canvas, scene_capture, editing
from remi.features.images.operators import Remi_OT_AddImage
from remi.features.cloud import projects
from remi.integrations.remi_cloud.workspace_worker import scope_key

remi.register()
ctx = bpy.context
state = ctx.window_manager.remi_cloud
team = "00000000-0000-4000-8000-000000000001"
base = "http://127.0.0.1:5846/api/v1"
workspace = {
    "base_url": base, "user_id": "owner", "worker": "first", "ready": True,
    "project_id": team, "revision": 1, "catalog": {"projects": [{"id": team, "name": "Team"}]},
    "snapshot": {"assets": [{"id": "mesh", "kind": "mesh", "title": "Shared", "uploadStatus": "uploading"}],
                 "cards": {"mesh": {"x": 1, "y": 2, "revision": 1}}},
}
profile = {"signed_in": True, "user_id": "owner", "state": "signed_in"}
with TemporaryDirectory() as tmp, patch.dict(os.environ, REMI_BOARD_LAYOUT=str(Path(tmp)/"layout.json")), \
     patch.object(adapter.runtime, "workspace_cache", Path(tmp)), \
     patch.object(adapter.runtime, "status", return_value=profile), \
     patch.object(adapter.runtime, "workspace_status", return_value=workspace), \
     patch.object(adapter.runtime, "workspace_live") as preview:
    state.base_url = base
    state.signed_in = True
    projects.tick(ctx)
    assert state.project == team
    ctx.scene.remi_image.output = str(Path(tmp)/"gallery")
    with ctx.temp_override(area=ctx.screen.areas[0]):
        mounted = canvas.Board(ctx)
        canvas.BOARD = mounted
        mounted.load(ctx, [])
    sync = adapter.get_sync(mounted)
    sync.tick(ctx)
    assert canvas.board_ready(ctx)
    # The account can change after the adapter validates the board but
    # before the process writes a command. Neither user may get that edit.
    with patch.object(adapter.runtime, "status", side_effect=[profile, {**profile, "user_id": "other"}]):
        assert sync.command(ctx, "positions", cards={"mesh": {"x": 1, "y": 2}}) is None
    assert not list(Path(tmp).glob("*/outbox/*.json"))
    original = list(mounted.positions["cloud-mesh"])
    mesh = mounted.catalog.assets["cloud-mesh"]
    outbox = Path(tmp)/scope_key(base, "owner")/"outbox"
    mesh_path = Path(tmp)/"source.glb"
    mesh_path.write_bytes(b"synthetic mesh")
    mesh.artifact = str(mesh_path)
    adapter.marker(mesh).update(job=True, signature=adapter.signature(mesh))
    for phase in ("RUNNING", "QUEUED"):
        mesh.state = phase
        assert bpy.ops.remi_board.delete(path=mesh.id) == {"CANCELLED"}
        assert not mesh.hidden and mesh_path.is_file() and not list(outbox.glob("*.json"))
    mesh.state = "READY"
    assert bpy.ops.remi_board.delete(path=mesh.id) == {"FINISHED"}
    assert mesh.hidden and mesh_path.is_file()
    rejected = next(outbox.glob("*.json"))
    assert json.loads(rejected.read_text())["action"] == "delete"
    rejected.rename(rejected.with_suffix(".failed"))
    workspace["errors"] = {rejected.stem: {"message": "Job is still running"}}
    sync.apply(ctx, workspace)
    assert not sync.deleted_pending and not sync.pending
    assert not mesh.hidden and mesh.id in mounted.order and mounted.positions[mesh.id] == original
    assert mesh_path.is_file() and sync.notice == "Job is still running"
    sync.collect(ctx)
    assert not list(outbox.glob("*.json")), "rejected deletion was retried"
    dialog = SimpleNamespace(_source_catalog=mounted.catalog)
    mounted.card_drag = {"positions": {"cloud-mesh": original}}
    mounted.dragging_positions.add("cloud-mesh")
    mounted.positions["cloud-mesh"] = [999, 999]
    sync.live_move(ctx, ["cloud-mesh"])
    preview.assert_called_once()
    preview.reset_mock()
    state.project = "default"
    assert not mounted.dragging_positions and mounted.positions["cloud-mesh"] == original
    source = Path(tmp)/"private.png"
    source.write_bytes(b"synthetic local file")
    assert not canvas.board_ready(ctx)
    assert not scene_capture.active_board(ctx)
    assert canvas.import_image_file(ctx, source) is None
    assert bpy.ops.remi.add_image(filepath=str(source)) == {"CANCELLED"}
    try:
        editing.catalog_for(ctx, editing=True)
        raise AssertionError("Previous project available to edit")
    except ValueError as exc:
        assert "project" in str(exc)
    assert not canvas.gallery_entries(ctx)
    assert canvas.layout_key(ctx) == mounted.layout_namespace
    assert not canvas.submit_current(ctx)
    assert bpy.ops.remi_board.delete(path="cloud-mesh") == {"CANCELLED"}
    try:
        canvas.add_selected_objects(ctx)
        raise AssertionError("Imported a scene object during a switch")
    except ValueError as exc:
        assert "project" in str(exc)
    sync.live_at = 0
    sync.live_move(ctx, ["cloud-mesh"])
    adapter.end_live(ctx, ["cloud-mesh"])
    preview.assert_not_called()
    canvas.save_layout(ctx)
    outbox = Path(tmp)/scope_key(base, "owner")/"outbox"
    assert [json.loads(p.read_text())["action"] for p in outbox.glob("*.json")] == ["switch"]
    assert not (Path(tmp)/"gallery").exists()
    # Reselecting the original team must not accept its pre-switch status.
    state.project = team
    projects.tick(ctx)
    assert not canvas.board_ready(ctx)
    assert len(list(outbox.glob("*.json"))) == 2
    for cmd in outbox.glob("*.json"):
        cmd.unlink()
    # A restarted worker has no in-memory receipts.
    workspace.update(worker="second", revision=2)
    projects.tick(ctx)
    assert canvas.board_ready(ctx)
    state.project = "default"
    request = next(outbox.glob("*.json"))
    request.unlink()
    workspace.update(project_id="default", receipts=[request.stem], revision=3, snapshot={})
    projects.tick(ctx)
    assert not canvas.board_ready(ctx), "old catalog still mounted"
    sync.tick(ctx)
    assert canvas.board_ready(ctx) and not canvas.board_ready(ctx, dialog)
    dialog.report = lambda *_: None
    dialog.filepath = str(source)
    assert Remi_OT_AddImage.execute(dialog, ctx) == {"CANCELLED"}
    assert not mounted.catalog.assets
    imported = canvas.import_image_file(ctx, source)
    assert imported and imported.is_relative_to(Path(mounted.layout_namespace))
    canvas.save_layout(ctx)
    commands = [json.loads(p.read_text()) for p in outbox.glob("*.json")]
    assert {p["project_id"] for p in commands} == {"default"}
    assert {p["action"] for p in commands} == {"asset", "positions"}
    state.project = "LOCAL"
    assert canvas.import_image_file(ctx, source) is None
    sync.tick(ctx)
    assert canvas.board_ready(ctx) and not ctx.scene.get(adapter.SCOPE_KEY)
    assert not mounted.catalog.assets, "private image leaked into local gallery"
    assert canvas.import_image_file(ctx, source)
    assert len(list(outbox.glob("*.json"))) == len(commands)
    # A prior .failed delete must not hide a card after a full remount.
    state.project = team
    switch = projects._requested[0]
    workspace.update(project_id=team, revision=4, receipts=[switch], snapshot={
        "assets": [{"id": "mesh", "kind": "mesh", "title": "Shared", "uploadStatus": "uploading"}],
        "cards": {"mesh": {"x": 1, "y": 2, "revision": 1}},
    })
    projects.tick(ctx)
    sync.tick(ctx)
    mesh = mounted.catalog.assets["cloud-mesh"]
    assert mesh.id in mounted.order and not mesh.hidden and not sync.deleted_pending
    mesh.artifact = str(mesh_path)
    assert bpy.ops.remi_board.delete(path=mesh.id) == {"FINISHED"}
    assert mesh_path.is_file(), "local file removed before server confirmation"
    sync.apply(ctx, {**workspace, "snapshot": {}, "receipts": [sync.deleted_pending[mesh.id]]})
    assert mesh.id not in mounted.catalog.assets and not mesh_path.exists()
    mounted.cleanup()
    canvas.BOARD = None
remi.unregister()
print("REMI_PROJECT_SWITCH_OK")
