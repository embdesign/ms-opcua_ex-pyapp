"""Recording storage core: schema, row records and the one writing thread.

This package is pure: it imports neither ``asyncua`` nor Qt, and nothing here
contacts a server. A recording is a document on disk; the live tap that feeds it
belongs to the protocol layer, and replay never constructs a client.
"""

from __future__ import annotations

from .export import (
    COMMENT_PREFIX,
    CSV_COLUMNS,
    EXPORT_FORMAT,
    EXPORT_VERSION,
    Coverage,
    ExportResult,
    coverage_lines,
    export_csv,
    export_json,
)
from .query import gap_rows, iter_value_rows, row_counts, value_rows
from .records import (
    COLUMNS,
    AuditRow,
    EventRow,
    GapRow,
    TransitionRow,
    ValueRow,
    redact_row,
)
from .replay import ReplayController, ReplayRow, ReplayState
from .schema import FORMAT, SCHEMA_VERSION, VERSION, check_document, connect, meta
from .store import RecordingStore, StoreStats
from .tap import RecordingSession, RecordingTap, ns_from_datetime

__all__ = [
    "COLUMNS",
    "COMMENT_PREFIX",
    "CSV_COLUMNS",
    "EXPORT_FORMAT",
    "EXPORT_VERSION",
    "FORMAT",
    "SCHEMA_VERSION",
    "VERSION",
    "AuditRow",
    "Coverage",
    "EventRow",
    "ExportResult",
    "GapRow",
    "RecordingSession",
    "RecordingStore",
    "RecordingTap",
    "ReplayController",
    "ReplayRow",
    "ReplayState",
    "StoreStats",
    "TransitionRow",
    "ValueRow",
    "check_document",
    "connect",
    "coverage_lines",
    "export_csv",
    "export_json",
    "gap_rows",
    "iter_value_rows",
    "meta",
    "ns_from_datetime",
    "redact_row",
    "row_counts",
    "value_rows",
]
