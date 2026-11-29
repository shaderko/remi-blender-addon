# Work log — shared card position sync

Date: 2026-11-29

## Problem

Moving a card in Blender could snap it back to an earlier position even when
nobody else had the board open. Every mouse move was written to the durable
outbox and PATCHed as a full card position, the worker then refreshed the whole
board and jobs, and `BoardSync.apply()` overwrote local positions from that
snapshot. There was no per-card version, no release commit, and a local move
could be lost while the worker was refreshing. `apply()` also reset every card's
scale to 1.0. A texture drop restored the splat origin only in memory, so the
next snapshot moved it back to the dropped point.

## Design now

Two independent paths, documented in [cloud_board_sync.md](cloud_board_sync.md):

- **Durable**: one `PATCH /board/cards` on release, with `baseRevision`; server
  returns per-card `revision`, `applied`, `rejected` and current cards. Only the
  touched cards are broadcast as `board.changed.cards`.
- **Ephemeral**: `board.move` over the existing WebSocket at ≤30 Hz, ≤64 cards,
  no database write. Redis (`REDIS_URL`) fans frames out across API instances;
  without it, local sockets are used. Receivers get `board.cards`.
- Blender commits only after a drag; `dragging_positions` prevents intermediate
  frames from entering the outbox. Dirty positions and their pending command ids
  are never overwritten by snapshots. Scales, zoom, pan and groups stay local.
- Texture drop / Escape restore the origin, send a final ephemeral restore, and
  force one durable origin commit so peers converge.
- The worker no longer treats a position receipt as “reload the whole board”,
  and `ready=False` no longer blocks local position writes.

## Files changed

### Add-on (`remi`)

- `features/cloud/board_sync.py` — per-card revisions, dirty tracking, delta
  application, release-only commits, live-frame writer/restorer, stale-snapshot
  guard, no scale reset.
- `features/board/canvas.py` — drag lifecycle, live frame calls, texture-drop
  origin restore + forced commit, stop/cleanup.
- `features/board/organizing.py` — group drag live frames and restore path.
- `integrations/remi_cloud/client.py` — `workspace_live` / `workspace_moves` IPC.
- `integrations/remi_cloud/workspace_worker.py` — coalesced card deltas,
  live-move sender, position receipts, no full refresh for positions.
- `integrations/remi_cloud/sdk/{realtime,embedded,workspace}.py` — `board.move`,
  `board.cards`, revision-aware validation; provenance hashes updated.
- New: `tests/blender_board_cloud_delta_regression.py`; end-to-end live move and
  revision assertions added to `tests/blender_cloud_project_sync.py`.
- New: `docs/cloud_board_sync.md` (transport/conflict/UX), this work log, README
  link.

### Cloud backend (`remi-cloud`)

- `apps/backend/db/cloud-board-schema.ts` + migration
  `20261129161521_board_card_revisions` — `cloud_board_card.revision` and
  `realtime_board_event.cards`.
- `features/cloud-board/{contracts,service}.ts` — revisioned writes, conditional
  updates, `applied`/`rejected`/`deleted`, card-only deltas.
- `features/projects/access.ts`, `features/cloud-api/realtime-events.ts` —
  carry card deltas through the committed event feed.
- `features/cloud-api/realtime.ts` + new `board-bus.ts` — `board.move` handling,
  Redis/local ephemeral fanout, `board.cards` delivery, write auth cache.
- `src/index.ts`, `.env.example` — wire `REDIS_URL`.
- Tests: new `cloud-board-database.test.ts` and `cloud-board-realtime.test.ts`;
  updated integration expectations for revisions and smaller event counts.
- Docs: `docs/realtime.md`, SDK `docs/realtime.md`.

### Web board (`remi-cloud` frontend)

- `app/lib/board/cloud-sync.ts` — separate revision map, `applyRemote`, live
  frames, base revisions on patches, response-driven updates instead of a full
  refresh after every commit.
- `app/lib/cloud/realtime.ts` — parse `board.cards`, expose `sendBoardMove`,
  allow card deltas on `board.changed`.
- `app/components/app/board/use-cloud-board.ts` — wire live sender and apply
  deltas without restoring the board.
- Tests for per-card ordering, stale ephemeral frames, pending-local priority
  and coalesced live messages.

## Verification run

- Add-on target: `blender_board_cloud_delta_regression.py`,
  `blender_cloud_sync_responsiveness.py`,
  `blender_cloud_project_sync.py` against the real fixture backend + PostgreSQL:
  all OK. The end-to-end test also verifies one ephemeral live frame is not
  persisted before release.
- Backend: `tsc --noEmit`, `drizzle-kit check`, 894 tests passed with
  `TEST_DATABASE_URL` (6 skipped; Redis integration test skips in the Vite Node
  runner, production runs Bun).
- Frontend: `tsc`, 222 tests passed, production build passed.
- Python SDK: 198 tests + 19 subtests passed against the real Bun WebSocket
  fixture.
- SDK provenance hashes rechecked: no mismatches.

## Deployment notes / follow-ups

1. Run the new backend migration before deploying the updated add-on/web.
2. Set `REDIS_URL` on multi-instance backend deployments. Without it, live drag
   previews only cross sockets on the same instance; durable commits still sync.
3. The committed event feed remains the reconnect source. A client that misses
   ephemeral frames still gets the final committed card revision.
4. Future work: batch commits for very large multi-card selections; consider a
   drag lease/ghost timeout for clients that crash mid-drag; add a conflict
   indicator instead of silently adopting the server card on a rejected base.

## Linear-ready issue summary

Title: **Versioned per-card board position sync**

Description: Replace whole-board position snapshots with per-card deltas.
Emit ephemeral drag frames over WebSocket/Redis, commit one revisioned PATCH on
release, and prevent snapshots from overwriting dirty local positions. Restore
texture-drop origins locally and durably. Do not sync or reset local scale/zoom.

Acceptance criteria:

- no position PATCH during a drag;
- one card delta per committed card, never a whole-board broadcast for a move;
- a stale snapshot cannot move a card with a dirty local position;
- resize/zoom survive remote position changes;
- texture drop returns the splat to its origin on every client;
- a release during worker refresh is still committed;
- live frames are not persisted and are ignored when older than the local
  revision;
- backend has a revision migration and `REDIS_URL` fanout for multi-instance;
- add-on, web, backend and Python SDK tests pass.
