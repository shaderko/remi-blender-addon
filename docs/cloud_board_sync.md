# Shared board card positions

Card positions use two separate paths. They must not be mixed: a live drag is
not a durable edit, and a board snapshot is not a cursor stream.

## Durable path (assets and release)

`features/cloud/board_sync.py` writes small JSON commands to the worker outbox.
`integrations/remi_cloud/workspace_worker.py` executes them in an isolated
process. Asset uploads, deletions, annotations and position commits keep their
existing retry, receipt and content-hash behavior.

A position commit is one `PATCH /board/cards` with the dragged cards and the
server revision each local point was based on:

```json
{"cards":{"card-id":{"x":91.5,"y":-12.25,"baseRevision":7}}}
```

The server stores one `revision` per card and returns the current state:

```json
{"saved":true,
 "cards":{"card-id":{"x":91.5,"y":-12.25,"revision":8}},
 "applied":["card-id"],"rejected":[],"deleted":[]}
```

`baseRevision` is optional for older clients. A mismatch returns the current
card in `rejected`; it never silently overwrites a newer move. A committed
position change is broadcast as `board.changed.cards` containing only the
touched cards. Structural changes (new input, upload card, deletion) omit
`cards` and still ask clients to reload board structure.

## Ephemeral path (live drag)

While the pointer moves, the board writes only the latest frame to the worker's
`live.json`. The worker sends `board.move` over the existing WebSocket:

```json
{"v":1,"type":"board.move","id":"live_...","cards":{
  "card-id":{"x":91.5,"y":-12.25,"baseRevision":7}}}
```

The realtime server validates the small frame, authorizes the project, and
fans it out through Redis (`REDIS_URL`) or local sockets. Nothing is written to
PostgreSQL. Receivers get `board.cards` with `ephemeral: true`; the frame is
ignored when its `baseRevision` is older than the card revision they already
know. Blender coalesces frames to 30 Hz and caps a frame at 64 cards.

## Client invariants

- `Board.dragging_positions` blocks position commits while a card is moving.
- `BoardSync.dirty` holds the last local point and its PATCH command id. A full
  snapshot or delta cannot overwrite a dirty card.
- `BoardSync.revisions` holds the last server revision applied per card.
  Committed deltas are applied only when their revision is newer.
- A receipt clears dirtiness only when the committed point matches what was
  sent, or when the server rejected the base and the local user has no newer
  point.
- A not-ready worker refresh never blocks local position writes. The old
  `ready` gate is only for applying snapshots.
- `scales`, zoom, pan and groups are local presentation state. Position sync
  never writes them.

## Texture drop and cancel

A texture drop is a gesture, not a move:

1. live frames show the splat over the mesh;
2. release restores `drag["origin"]` in memory;
3. a final ephemeral frame restores the origin on other clients;
4. `force_positions` makes the next durable collect commit the origin even
   though it equals the old server position;
5. `queue_texture` creates the result card beside the mesh.

Escape and outside-release follow the same restore/force path. This is why the
source card returns to where it was picked up instead of staying next to the
mesh.

## Tests

- `tests/blender_board_cloud_delta_regression.py` checks release-only commits,
  stale-snapshot rejection, scale preservation, live base revisions and the
  texture-drop restore path.
- `tests/blender_cloud_project_sync.py` runs the real worker against the real
  fixture backend, including one ephemeral live frame and its non-persistence.
- `apps/frontend/tests/cloud-board-sync.test.ts` and
  `apps/backend/tests/cloud-board-database.test.ts` cover deltas, revisions,
  stale writes, `onlyMissing` and Redis/local fanout.
