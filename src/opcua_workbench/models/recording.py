"""Recording storage vocabulary: segment states, close reasons, gap kinds.

These are storage states, not result states: a recording is *closed* or
*partial*, never "passed" or "failed". The audit outcome column reuses the
shared ``STATUS_*`` vocabulary from :mod:`.common` — this module never
invents a second result-state family.
"""

from __future__ import annotations

from enum import StrEnum

#: The document format written into the ``meta`` table of every recording.
RECORDING_FORMAT = "opcua-workbench-recording"


class SegmentState(StrEnum):
    """Lifecycle of one recording segment as stored in the database."""

    RECORDING = "recording"
    CLOSING = "closing"
    CLOSED = "closed"
    PARTIAL = "partial"


class CloseReason(StrEnum):
    """Why a segment stopped. Only the store can attribute its own failures."""

    OPERATOR = "operator"
    SHUTDOWN = "shutdown"
    WRITER_ERROR = "writer_error"
    DISK_FULL = "disk_full"


class GapKind(StrEnum):
    """Why rows are missing. Every drop is persisted as one of these."""

    BACKPRESSURE = "backpressure"
    WRITER_ERROR = "writer_error"
    DISK_FULL = "disk_full"
    SHUTDOWN = "shutdown"
    OVERFLOW = "overflow"


#: The audit ``kind`` values the recording layer accepts. ``guarded-operation``
#: is defined now and stays dormant until Phase 5 wires the guarded senders.
AUDIT_KINDS = ("functional-tests", "condition-refresh", "guarded-operation")
