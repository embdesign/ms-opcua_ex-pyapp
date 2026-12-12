"""Recording storage: the one SQLite writer, its schema and its row records.

This package is the single owner of the recording database. It is pure —
stdlib ``sqlite3`` plus the models — so it imports neither ``asyncua`` nor Qt
nor ``asyncio``, and it can never contact a device: a recording is written
from notification objects that were already delivered, and replay/offline
analysis never constructs a client (``tests/unit/test_layer_boundaries.py``
enforces all of this).

The public surface:

* :class:`RecordingStore` — the only writer: bounded queue, one daemon thread,
  transactional batches, drop-newest backpressure with persisted gap evidence.
* The row records (:class:`ValueSampleRow`, :class:`EventRow`,
  :class:`ConnectionRow`, :class:`AuditRow`, :class:`GapRow`) — the storage
  form of the notification models, preserving data before any GUI truncation.
* The schema constants (:data:`SCHEMA_VERSION`, :data:`DDL_STATEMENTS`,
  :data:`WRITER_PRAGMAS`, :data:`READER_PRAGMAS`) — the versioned document
  identity that readers check before trusting a file.
* :func:`open_recording` / :class:`RecordingCatalog` — the only reader: a
  ``mode=ro`` connection, bounded paged queries and a trend built by the one
  series builder in ``trend.py``.
* ``recording.export`` — streamed JSON/CSV writers with an honest coverage
  block; ``recording.retention`` — opt-in segment deletion and pruning.

* :class:`RecordingTap` — the capture tap: the only place a live notification
  object becomes a row, installed as a tee in front of the runner's progress
  callback so what is stored is the pre-GUI-truncation form.

Replay lives in ``recording.replay``.
"""

from __future__ import annotations

from .export import (
    EVENT_COLUMNS,
    EXPORT_FORMAT,
    EXPORT_VERSION,
    SAMPLE_COLUMNS,
    ExportReport,
    export_recording_csv,
    export_recording_json,
)
from .query import RecordingCatalog, open_recording
from .records import (
    AuditRow,
    BatchInfo,
    ConnectionRow,
    EventRow,
    GapRow,
    RecordingRow,
    RecordingStatus,
    SegmentInfo,
    StreamInfo,
    ValueSampleRow,
    redact_row,
)
from .replay import ReplayController, ReplayItem, ReplayStatus
from .retention import PruneReport, delete_segment, prune
from .schema import (
    DDL_STATEMENTS,
    READER_PRAGMAS,
    ROW_TABLES,
    SCHEMA_FIRST_VERSION,
    SCHEMA_VERSION,
    WRITER_PRAGMAS,
)
from .store import ConnectionFactory, RecordingStore
from .tap import RecordingTap

__all__ = [
    "DDL_STATEMENTS",
    "EVENT_COLUMNS",
    "EXPORT_FORMAT",
    "EXPORT_VERSION",
    "READER_PRAGMAS",
    "ROW_TABLES",
    "SAMPLE_COLUMNS",
    "SCHEMA_FIRST_VERSION",
    "SCHEMA_VERSION",
    "WRITER_PRAGMAS",
    "AuditRow",
    "BatchInfo",
    "ConnectionFactory",
    "ConnectionRow",
    "EventRow",
    "ExportReport",
    "GapRow",
    "PruneReport",
    "RecordingCatalog",
    "RecordingRow",
    "RecordingStatus",
    "RecordingStore",
    "RecordingTap",
    "ReplayController",
    "ReplayItem",
    "ReplayStatus",
    "SegmentInfo",
    "StreamInfo",
    "ValueSampleRow",
    "delete_segment",
    "export_recording_csv",
    "export_recording_json",
    "open_recording",
    "prune",
    "redact_row",
]
