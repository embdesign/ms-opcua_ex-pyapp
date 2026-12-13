# Recording file format (`opcua-workbench-recording`, version 1)

This document describes the on-disk format of a workbench recording, as
implemented in `src/opcua_workbench/recording/` (pure storage core: no
`asyncua`, no Qt, no asyncio — enforced by
`tests/unit/test_layer_boundaries.py`). It is the reference for anyone
reading a recording with another tool; the workbench itself reads recordings
only through `recording/query.py::RecordingCatalog`.

A recording is **one file = one SQLite database** in WAL mode. The file is
written by exactly one writer thread inside the application that started it
(`recording/store.py::RecordingStore`); every other reader — the Recordings
page, the trend chart, the replay controller, the exporters — opens its own
short-lived **read-only** connection (`file:…?mode=ro`, `query_only=ON`). A
SQLite connection belongs to the thread that opened it, so no component keeps
a catalog alive across threads.

## Identity and versioning

The `meta` table carries the document identity:

| key       | value                       |
| --------- | --------------------------- |
| `format`  | `opcua-workbench-recording` |
| `version` | `1` (integer, as text)      |

`RecordingCatalog` refuses a file whose `format` is not exactly that string
and whose `version` is above `SCHEMA_VERSION`, with a `RecordingFormatError`
that names the file ("written by a newer build"). A missing `meta` row is
refused the same way — a foreign SQLite file is never half-read.
`SCHEMA_FIRST_VERSION` is the lowest version still readable.

## What a recording is — and is not (honesty contract)

- It is an **observation log written while the operator was watching**: values
  the client received, events the client received, connection transitions the
  client observed, and audits of what the operator ran. It is not a historian
  and it does not backfill.
- It makes **no lossless claim**. When the writer cannot keep up, the store
  drops the **newest** row (never a queued one), counts the drop, and persists
  the loss as a `gap_record`. The invariant `committed + dropped == offered`
  is asserted by the tests and reported by every status line and export.
- Durability is proven for a **process kill** (SIGKILL): WAL +
  `synchronous=NORMAL` guarantees that a *committed* batch survives, which is
  what `tests/integration/test_recording_durability.py` demonstrates. **No
  power-loss survival is claimed**, no encryption is provided, and no
  compression is applied.
- A `partial` segment (writer failure, disk full, close timeout) says so in
  `segment.state` and `segment.close_reason`; it is never presented as a
  clean recording.

## PRAGMAs

Writer connection (applied in order, `schema.WRITER_PRAGMAS`):
`journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=5000`,
`foreign_keys=ON`, `temp_store=MEMORY`, `journal_size_limit=4194304`,
`cache_size=-8192`, `wal_autocheckpoint=10000`. The raised autocheckpoint
only defers folding the WAL back into the main database — committed rows live
in the WAL either way, so throughput changes, durability does not; `close()`
still runs `wal_checkpoint(TRUNCATE)`. At the default 1000 pages, checkpointing
inside a commit was measured to stall single commits for 30–47 ms on the
development host.

Read-only connection (`schema.READER_PRAGMAS`): `busy_timeout=5000`,
`query_only=ON`.

## Tables

All timestamps are ISO-8601 UTC text (`…Z`), produced by
`models.common.iso_utc`. Every recorded row carries `segment_id` and the
`batch_id` of the transaction that committed it.

### `meta`
`key TEXT PRIMARY KEY, value TEXT NOT NULL` — the identity rows above.

### `segment` — one start/stop of the recorder
`id, name, endpoint_url, session_name, started_utc, stopped_utc, state,
close_reason, config_json, samples_written, events_written, dropped_total`.

- `state` ∈ `recording | closing | closed | partial` (`SegmentState`).
  A segment left in `recording` after a crash is honest: it *was* recording
  when the process died.
- `close_reason` ∈ `operator | shutdown | writer_error | disk_full`
  (`CloseReason`). Only the store attributes its own failures.
- `config_json` is the caller-supplied start configuration as a JSON object
  (the Recording page records the session's endpoint there). It holds facts
  only: passwords never reach the store at all. The writer bounds (queue
  capacity, batch size, flush interval) are clamped in the store constructor
  and are not persisted in the file.

### `stream` — one row per (segment, node) seen
`id, segment_id, node_id, first_seen_utc, last_seen_utc, sample_count,
dropped_count`, `UNIQUE (segment_id, node_id)`. The writer owns stream
bookkeeping (created and counted inside the batch transaction, so `submit()`
never touches the database). `sample_count` counts committed samples;
per-stream *loss* is carried by `gap_record.stream_id`, not by
`stream.dropped_count` (which the current writer leaves at 0).

### `value_sample` — one received data-change
`id, batch_id, segment_id, stream_id, sequence, node_id, status,
variant_type, value_json, value_text, source_timestamp, server_timestamp,
received_utc, truncated`.

- `sequence` is per-stream, assigned by the writer inside the transaction.
- `value_json` is the JSON-safe form of the value as received; `value_text`
  is the un-truncated display text. Neither is re-decoded on read.
- `truncated=1` names a value the client had already shortened before the
  recording saw it.
- `received_utc` is the client's receive time — the replay clock.

### `event_record` — one received event notification
`id, batch_id, segment_id, sequence, event_type, event_type_id, source_node,
source_name, severity, message, time_utc, receive_time_utc, event_id,
condition_node_id, fields_json, received_utc`. `fields_json` holds the
complete field dict exactly as the events page displays it (same mapping, so
a field is never named one way live and another way offline).

### `connection_record` — one observed session transition
`id, batch_id, segment_id, state, previous_state, detail, source,
observed_utc`. `state` is the session vocabulary: `connected`,
`disconnected`, `connection_lost`, `reconnecting`. A subscription fact is
never recorded here (a non-Good monitor status becomes a `gap_record`).

### `audit_record` — one operator-run operation
`id, batch_id, segment_id, kind, operation, target, outcome, detail,
authority, requested_utc`. `kind` ∈ `functional-tests | condition-refresh |
guarded-operation` (`AUDIT_KINDS`; the guarded kind is defined now and stays
dormant until Phase 5 wires the guarded senders). `outcome` uses the shared
status vocabulary (`passed/failed/skipped/cancelled/outcome_unknown`).

### `gap_record` — persisted evidence of missing rows
`id, batch_id, segment_id, stream_id, kind, first_sequence, last_sequence,
dropped_count, reason, detected_utc`. `kind` ∈ `backpressure | writer_error |
disk_full | shutdown | overflow` (`GapKind`):

- `backpressure` — the queue was full and the **newest** row was dropped
  (coalesced per stream into the next batch).
- `overflow` — a subscription reported a non-Good status: the server itself
  said it dropped notifications.
- `writer_error` / `disk_full` / `shutdown` — the writer lost rows it could
  not commit (diagnostic gaps do not double-count the segment's `dropped_total`).

### `batch` — the durability witness
`id, segment_id, committed_utc, rows, counts_json, first_id, last_id`.
Every committed transaction inserts its rows **and** its own batch row inside
the same `BEGIN IMMEDIATE`. A reader can therefore prove, per batch, that
`rows` equals the sum of `counts_json` and that each table's count of rows
carrying that `batch_id` matches its declared count — and that no recorded
row exists without its witness. A missing batch is a reported gap, never a
silent hole. This is what the SIGKILL durability test verifies after reopening
the file.

Indexes cover `(segment_id, received_utc)` on the time-ordered tables,
`(segment_id, node_id, received_utc)` on samples, and per-segment indexes on
the rest.

## Secrets

Every free-text field passes through the shared secret redactor
(`logging_setup.redact_row`) at `submit()` time — before the row is queued —
so a password that appears in a value, message or detail is stored redacted.
Passwords and key passwords never enter the store at all. The durability test
scans the raw file bytes, the `-wal`/`-shm` sidecars, the JSON/CSV exports and
the log bus for a sentinel and requires it to be absent.

## Export documents

`recording/export.py` writes the rows a recording **already holds** (paged
`LIMIT`/`OFFSET` over the catalog; a server is never contacted):

- **JSON**: `format="opcua-workbench-recording"`, `version=1`, a
  `recording` block (path, endpoint, session, segment identity and state),
  `samples[]`, optional `events[]`, and a `coverage` block written last from
  what was actually written: `rows_requested`, `rows_written`, `dropped`,
  `gaps`, `truncated`. A cut at `MAX_RECORDING_EXPORT_ROWS` is named there,
  never silent.
- **CSV**: one header row plus one row per sample or event, UTF-8 with BOM
  (like the history log). The headers are the `SAMPLE_COLUMNS` /
  `EVENT_COLUMNS` constants; a test asserts the file's first line equals them.

Both write to a temp file renamed into place, so a failed export never leaves
a half-written target.

## Retention

`recording/retention.py`: `delete_segment` refuses a segment that is not
closed; `prune(path, enabled=False, …)` returns its report **without opening
the file for writing** when disabled (retention is manual by default — the
default settings never delete anything an operator recorded).

## Replay

`recording/replay.py::ReplayController` is pull-based and clock-free: it
materialises the merged sample+event timeline (by time, then sequence) in its
constructor, then `advance(elapsed_ms)` / `step()` / `seek(ms)` /
`set_speed()` are pure state transitions. The GUI owns the timer. Replay
touches no SQLite after construction and never contacts a device —
`tests/integration/test_recording_replay_isolation.py` proves it with
poisoned sockets and an import blocker. The UI labels it
*"from the recording, not the device"*.

## Throughput (measured, not promised)

The storage tier is designed for 4 streams × 200 nodes × 100 samples/s
(80 000 rows/s across four stores). `tests/unit/test_recording_throughput.py`
offers that volume to four real stores and asserts the conservation invariant
always holds and the **sustained writer rate** — measured over a *gated drain*,
where the whole backlog is queued while every writer is parked on a connect
gate and then released, so only the writer threads run during the timed window
(the claim is the best of several such drains, each on fresh files — a single
timed window inside the full suite can be preempted by unrelated host work,
and every round must still satisfy conservation and read-back) — reaches at
least **5 % of the target**, an order-of-magnitude guard (operator-approved).
The writers are GIL/CPU-bound, so the rate scales with host load: the
development host measures 15.6–18.7k rows/s (19.5–23.4 %) on an idle host and
7.6–9.2k (9.5–11.5 %) while other applications are busy, across four concurrent
GIL-bound writers, while raw SQLite with the same schema does 1.6M rows/s — the
gap is the Python hot path and the GIL, not the database. The floor sits an
order of magnitude below the idle rate so a per-row-statement or
checkpoint-stall regression is caught without flaking on load. `scripts/benchmark_recording.py` measures the full
paced-arrival scenario on the target machine and is operator-run; a paced
producer in the same process is itself GIL-bound, so no in-process test
measures end-to-end arrival. The demo server produces values at 1 Hz, so no
automated test claims the rate — and no claim of losslessness, power-loss
survival, encryption or historian semantics appears anywhere.
