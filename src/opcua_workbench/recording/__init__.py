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

The mapping from a live notification to a row lives in ``recording.tap``
(Increment 2); offline querying in ``recording.query`` and replay in
``recording.replay`` arrive with later increments.
"""

from __future__ import annotations

from .records import (
    AuditRow,
    ConnectionRow,
    EventRow,
    GapRow,
    RecordingRow,
    RecordingStatus,
    SegmentInfo,
    ValueSampleRow,
)
from .schema import (
    DDL_STATEMENTS,
    READER_PRAGMAS,
    ROW_TABLES,
    SCHEMA_FIRST_VERSION,
    SCHEMA_VERSION,
    WRITER_PRAGMAS,
)
from .store import ConnectionFactory, RecordingStore

__all__ = [
    "DDL_STATEMENTS",
    "READER_PRAGMAS",
    "ROW_TABLES",
    "SCHEMA_FIRST_VERSION",
    "SCHEMA_VERSION",
    "WRITER_PRAGMAS",
    "AuditRow",
    "ConnectionFactory",
    "ConnectionRow",
    "EventRow",
    "GapRow",
    "RecordingRow",
    "RecordingStatus",
    "RecordingStore",
    "SegmentInfo",
    "ValueSampleRow",
]
