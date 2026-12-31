"""Saving and reopening a queued 3D job must never dispatch it twice."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import bpy

ROOT = Path(__file__).resolve().parents[1]
if "remi" not in sys.modules:
    spec = importlib.util.spec_from_file_location(
        "remi", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    addon = importlib.util.module_from_spec(spec)
    sys.modules["remi"] = addon
    spec.loader.exec_module(addon)
else:
    addon = sys.modules["remi"]

from remi.features.board import canvas
from remi.features.board.assets import SCENE_ASSETS_KEY
from remi.features.cloud import board_sync
from remi.integrations.remi_cloud.client import runtime


def exercise(directory):
    runtime.workspace_cache = directory / "cache"
    profile = {"signed_in": True, "state": "signed_in", "user_id": "test-owner",
               "capabilities": {"enabled": True, "operations": {"generate": True},
                                "modelGeneration": {"model": "idol"}}}
    workspace = {"ready": True, "user_id": profile["user_id"], "project_id": "default",
                 "base_url": bpy.context.window_manager.remi_cloud.base_url, "revision": 1}
    profile.update(base_url=workspace["base_url"], project_id="default")
    scope = board_sync.scope(workspace)

    def mount():
        context = bpy.context
        context.window_manager.remi_cloud.signed_in = True
        context.scene.remi_generation.engine = "IDOL_CLOUD"
        context.scene.remi_generation.output = str(directory)
        context.scene.remi_image.output = str(directory)
        context.scene[board_sync.SCOPE_KEY] = scope
        with context.temp_override(area=context.screen.areas[0]):
            board = canvas.Board(context)
            canvas.BOARD = board
            board.load(context, [])
        sync = board_sync.get_sync(board)
        sync.scope = scope
        sync.project_id = "default"
        return board, sync

    with patch.object(runtime, "status", side_effect=lambda: dict(profile)), \
         patch.object(runtime, "workspace_status", return_value=workspace), \
         patch.object(runtime, "workspace_command", return_value="offline"), \
         patch.object(runtime, "command") as dispatch:
        board, sync = mount()
        source = {"id": "original", "file": {"id": "image", "kind": "image", "sha256": "0"*64},
                  "title": "Source", "path": str(ROOT / "assets/remi_logo.png")}
        workspace["snapshot"] = {"assets": [source], "inputs": [source],
                                 "cards": {"original": {"x": 0, "y": 0, "revision": 1}}}
        sync.apply(bpy.context, workspace)
        board.selected = {"cloud-original"}
        assert canvas.start_splat(bpy.context)
        local_id = next(iter(board.selected))
        board.runner.tick(bpy.context, board.catalog)
        assert dispatch.call_count == 1
        profile.update(state="job_running", job_id="accepted-job", request_path="request.json")
        board.runner.tick(bpy.context, board.catalog)
        remote = {"id": "accepted-job", "title": "Generation",
                  "job": {"operation": "generate", "status": "queued", "inputFileIds": ["image"]}}
        workspace["snapshot"]["assets"].append(remote)
        workspace["snapshot"]["cards"]["accepted-job"] = {"x": 2, "y": 3, "revision": 1, "parent": "original"}
        sync.apply(bpy.context, workspace)
        canvas.stop_board()
        row = next(item for item in json.loads(bpy.context.scene[SCENE_ASSETS_KEY])["assets"]
                   if item["id"] == local_id)
        assert row["state"] == "INTERRUPTED" and row["settings"]["cloud"]["card_id"] == "accepted-job"
        saved = str(directory / "job.blend")
        bpy.ops.wm.save_as_mainfile(filepath=saved, compress=False)
        bpy.ops.wm.open_mainfile(filepath=saved, load_ui=False)
        profile.update(state="signed_in")
        profile.pop("job_id")
        profile.pop("request_path")
        board, sync = mount()
        assert board.catalog.assets[local_id].state == "INTERRUPTED"
        for state in ("queued", "running", "queued"):
            remote["job"]["status"] = state
            sync.apply(bpy.context, workspace)
            assert board.catalog.assets[local_id].state == state.upper()
            board.runner.tick(bpy.context, board.catalog)
            assert dispatch.call_count == 1 and board.runner.job is None
        # The observed card must not hold up an explicit new request.
        board.selected = {"cloud-original"}
        assert canvas.start_splat(bpy.context)
        next_id = next(iter(board.selected))
        board.runner.tick(bpy.context, board.catalog)
        assert dispatch.call_count == 2 and board.runner.asset_id == next_id != local_id
        canvas.stop_board()


with tempfile.TemporaryDirectory(prefix="remi-reopen-") as tmp:
    os.environ["REMI_BOARD_LAYOUT"] = str(Path(tmp) / "layout.json")
    addon.register()
    try:
        exercise(Path(tmp))
    finally:
        canvas.BOARD = None
        addon.unregister()
print("REMI_BOARD_GENERATION_REOPEN_OK")
