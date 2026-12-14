# Recording format (storage core)

A recording is one SQLite database in WAL mode, written by exactly one thread.
This document describes what the storage core writes, how live observations reach
it, and how a replay reads it back. Export and retention arrive with the next
Phase 4 increments.

## Two ways in, one way out

* **Writing** goes through `recording/schema.py::connect()`, which creates the
  database, applies the pragmas and stamps the identity. Only the store's writer
  thread writes.
* **Reading** goes through `recording/schema.py::open_readonly()`, which opens the
  file with `mode=ro`, creates nothing and changes no row. `recording/query.py` is
  the only reader. A file that is not a recording is therefore refused **as it is**
  — it is never adopted into the format, and a missing file is named rather than
  created.

## Identity

The `meta` table carries the document identity:

| key | value |
|---|---|
| `format` | `opcua-workbench-recording` |
| `version` | `1` (the document version this build writes) |
| `schema` | `1` (the DDL version; bumped when a table changes) |

`recording.schema.check_document()` refuses a file whose `format` differs and a
`version` newer than this build ("written by a newer build"). A loader filters
unknown keys instead of failing on them.

## Pragmas

`journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`. These are the
documented compromise: committed batches survive a process crash, and **no
power-loss or lossless guarantee is made**.

## Tables

| table | holds |
|---|---|
| `batches` | one row per committed transaction: `opened_ns`, `committed_ns`, `rows`, `dropped_before` (the durability witness) |
| `value_samples` | `session`, `node_id`, `value_text`, `status`, `source_ns`, `server_ns`, `received_ns` |
| `events` | `session`, `event_type`, `source_name`, `source_node`, `severity`, `message`, `event_ns`, `received_ns`, `fields` (JSON) |
| `transitions` | `session`, `state`, `endpoint`, `at_ns` |
| `audits` | `session`, `operation`, `outcome`, `detail`, `at_ns` |
| `gaps` | `at_ns`, `dropped`, `reason` — evidence that rows were lost |

Every row table references `batches(id)`, so a row always belongs to a committed
transaction. Values are **text**, stringified by the producer before any GUI
truncation; an event keeps every field the server sent, with credential-shaped
keys removed by `records.redact_row()`.

## Conservation and backpressure

* `committed + dropped == offered` holds at all times; both are exposed by
  `RecordingStore.stats()`.
* The queue is bounded (`defaults.RECORDING_MAX_PENDING_ROWS`). When it is full
  the **newest** row is dropped — never the oldest — and the drop is counted.
* Every dropped row eventually appears as a `gaps` row with the number of lost
  rows, so a recording can never look complete when it is not.
* A batch is `defaults.RECORDING_BATCH_ROWS` rows (or whatever is queued when an
  idle writer flushes). `RecordingStore.flush()` waits for the queue to drain and
  the last batch to commit.

## Conversion (the tap)

`recording/tap.py` is the only place a domain object becomes a row:

| from | row | notes |
|---|---|---|
| `models.MonitorSample` | `value_samples` | value text as the producer stringified it, its own status, source/server/received timestamps as nanoseconds |
| `models.EventRecord` | `events` | every field, JSON, credential-shaped keys removed |
| a connection transition | `transitions` | state text and endpoint, never a credential |
| an operator action | `audits` | operation, outcome and detail |

`ns_from_datetime()` keeps a missing timestamp missing (`NULL`), never zero.
`RecordingSession` wires one store to one tap and records the start/stop
transitions itself. The **Recording** editor (Sessions → **Recording…**) owns one
`RecordingSession` per session and is the only GUI surface that starts one; the
session's monitor and event editors hand it their notifications through a tap
provider, so a value is stored before any GUI truncation.

## Replay

`recording/replay.py::ReplayController` replays value rows that are already
stored, and nothing else:

* It is **pull-based and clock-free**. `take(delta_ns)` advances the playhead by
  the amount the caller reports and returns the rows that fell due; the controller
  never samples a clock and never sleeps. The Recording page's `QTimer`
  (`REPLAY_TICK_MS`, 100 ms) is the only clock a replay has.
* It is **bounded**: `defaults.RECORDING_MAX_REPLAY_ROWS` rows per replay, and a
  loader that hit the bound sets the controller's `truncated` flag, which the page
  states instead of silently replaying part of a file.
* Speed is bounded (`defaults.RECORDING_MAX_REPLAY_SPEED`); a speed of zero or
  below, or above the bound, is refused by name and the previous speed stays.
* `seek()` clamps to the recorded span, places the playhead before the first row at
  or after the position (so seeking to a row's own time delivers that row) and
  clears the page's table, which then shows what was delivered since the seek.
* Offsets are **recording time**: a gap or a long pause replays as the time it
  really took. The page names the drops the file records, because a replay cannot
  show what was never stored.
* A replay **never constructs a client**, never resolves an endpoint and never
  contacts a server; `tests/unit/test_layer_boundaries.py` and
  `tests/unit/test_recording_replay.py` enforce that.

## Export

`recording/export.py` writes a recording out as a streamed **JSON** or **CSV**
document. It never materialises the recording: rows come from
`query.iter_value_rows()`, which fetches bounded chunks over a read-only
connection, and each row is written as it arrives.

Every export starts with a **coverage block** — the block is written first, so it
is computed from the file before the rows are streamed (a `COUNT(*)`, a
`MIN`/`MAX` receive time and the distinct sessions/nodes, never a full read):

| fact | why it is there |
|---|---|
| `source_format` / `source_version` | which document the rows came from |
| `sessions` / `nodes` | what the export can and cannot speak about |
| `first_ns` / `last_ns` / `span_ns` | the span actually exported |
| `value_rows` / `source_value_rows` | written rows versus rows the source held |
| `table_counts` | the whole recording's row counts, not just the values |
| `gaps` / `dropped_rows` | the source's own evidence of lost rows |
| `truncated` | true when a bound (`limit=`) cut the export short |

The JSON document is `format = opcua-workbench-recording-export`, `version = 1`,
with `coverage` and a `rows` array of
`{session, node_id, value_text, status, source_ns, server_ns, received_ns}`.

The CSV document prints the same coverage as `#` lines, then a header row
(`session,node_id,value_text,status,source_ns,server_ns,received_ns`) and the rows.
A reader that skips `#` lines sees a plain table; the block is printed rather than
omitted, because a CSV of values with hidden gaps would look complete. A missing
timestamp is an empty field, never a zero.

If the recording is still being written and grows while the export runs, the block
says so (`the recording changed while exporting: N of M row(s) were written`)
instead of disagreeing with the rows beneath it. An empty recording exports an
empty `rows` array with `first_ns = null`; nothing is inferred from absence.

## Retention

Retention is **off by default** and always runs as a plan:

* `recording/retention.py::RetentionPolicy` carries the limits
  (`recording_retention_enabled`, `..._days`, `..._megabytes` in `AppSettings`,
  described once in `settings_registry.py`). With `enabled=False` every file is
  kept and the plan says why (`retention is off (manual by default)`).
* `plan_retention()` is pure: it takes file facts and one clock reading and
  returns one decision per file with its reason (age, size oldest-first, in use,
  within the limits). The size rule stops as soon as the total is under the limit.
* `apply_retention(plan, authorized_by=...)` deletes **only** the files the plan
  names, needs a non-empty authorisation, and reports a file that vanished as a
  problem instead of raising through an operator action. There is no undo.
* The **Recordings** library page lists every `*.db` in the recordings directory,
  marks a file that is not a recording as such and never plans it for removal, and
  removes nothing without the confirmation text in
  `operator_text.retention_confirmation_text`. A recording a session is still
  writing is passed as ``protected`` and kept with that reason.
* No automatic deletion happens at start-up or while recording: an operator asks
  for the plan and confirms it.

## What this core does not claim

No lossless recording, no power-loss durability, no encryption at rest and no
historian performance claim. Retention removes files only through a confirmed plan,
and no export claims to replace a backup: it is a copy of what the file held when it
ran.
