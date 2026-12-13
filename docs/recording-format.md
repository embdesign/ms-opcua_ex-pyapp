# Recording format (storage core)

A recording is one SQLite database in WAL mode, written by exactly one thread.
This document describes what the storage core writes; the live tap that feeds it
and the replay/export front ends arrive with the next Phase 4 increments.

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
transitions itself.

Nothing attaches a tap yet: the recording page that starts a recording is the next
increment, so **no GUI action writes a recording in this build**.

## What this core does not claim

No lossless recording, no power-loss durability, no encryption at rest and no
historian performance claim. Retention is not implemented here yet (it will be
manual by default); replay and export are next.
