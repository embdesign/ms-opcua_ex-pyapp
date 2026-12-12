"""Pure row records for the recording database.

Each row is a plain ``@dataclass(slots=True)`` that knows its table, its
columns and its values, so the writer thread can build an ``INSERT`` without a
per-table switch. ``batch_id`` is ``None`` until the writer commits the batch
that carries the row — the durability witness links every row to its batch.

These records are the storage form of the notification models; the mapping from
a ``MonitorNotification``/``EventNotification`` to a row lives in
:mod:`opcua_workbench.recording.tap`, not here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar


@dataclass(slots=True)
class ValueSampleRow:
    """One data-change value, stored before any GUI truncation."""

    segment_id: int
    sequence: int
    node_id: str
    status: str
    value_text: str
    received_utc: str
    #: Assigned by the writer thread when the row is committed, never by the caller.
    stream_id: int | None = None
    variant_type: str | None = None
    value_json: str | None = None
    source_timestamp: str | None = None
    server_timestamp: str | None = None
    truncated: bool = False
    batch_id: int | None = None

    table: ClassVar[str] = "value_sample"
    columns: ClassVar[tuple[str, ...]] = (
        "segment_id",
        "stream_id",
        "sequence",
        "node_id",
        "status",
        "variant_type",
        "value_json",
        "value_text",
        "source_timestamp",
        "server_timestamp",
        "received_utc",
        "truncated",
        "batch_id",
    )

    def values(self) -> tuple[Any, ...]:
        return (
            self.segment_id,
            self.stream_id,
            self.sequence,
            self.node_id,
            self.status,
            self.variant_type,
            self.value_json,
            self.value_text,
            self.source_timestamp,
            self.server_timestamp,
            self.received_utc,
            1 if self.truncated else 0,
            self.batch_id,
        )


@dataclass(slots=True)
class EventRow:
    """One event notification, with the complete field dictionary preserved."""

    segment_id: int
    sequence: int
    received_utc: str
    event_type: str = ""
    event_type_id: str = ""
    source_node: str = ""
    source_name: str = ""
    severity: int | None = None
    message: str = ""
    time_utc: str | None = None
    receive_time_utc: str | None = None
    event_id: str = ""
    condition_node_id: str = ""
    fields_json: str = "{}"
    batch_id: int | None = None

    table: ClassVar[str] = "event_record"
    columns: ClassVar[tuple[str, ...]] = (
        "segment_id",
        "sequence",
        "event_type",
        "event_type_id",
        "source_node",
        "source_name",
        "severity",
        "message",
        "time_utc",
        "receive_time_utc",
        "event_id",
        "condition_node_id",
        "fields_json",
        "received_utc",
        "batch_id",
    )

    def values(self) -> tuple[Any, ...]:
        return (
            self.segment_id,
            self.sequence,
            self.event_type,
            self.event_type_id,
            self.source_node,
            self.source_name,
            self.severity,
            self.message,
            self.time_utc,
            self.receive_time_utc,
            self.event_id,
            self.condition_node_id,
            self.fields_json,
            self.received_utc,
            self.batch_id,
        )


@dataclass(slots=True)
class ConnectionRow:
    """One connection-state transition observed for the session."""

    segment_id: int
    state: str
    observed_utc: str
    previous_state: str | None = None
    detail: str = ""
    source: str = ""
    batch_id: int | None = None

    table: ClassVar[str] = "connection_record"
    columns: ClassVar[tuple[str, ...]] = (
        "segment_id",
        "state",
        "previous_state",
        "detail",
        "source",
        "observed_utc",
        "batch_id",
    )

    def values(self) -> tuple[Any, ...]:
        return (
            self.segment_id,
            self.state,
            self.previous_state,
            self.detail,
            self.source,
            self.observed_utc,
            self.batch_id,
        )


@dataclass(slots=True)
class AuditRow:
    """One operation-audit outcome (functional tests, condition refresh, guarded op)."""

    segment_id: int
    kind: str
    operation: str
    outcome: str
    requested_utc: str
    target: str = ""
    detail: str = ""
    authority: str = ""
    batch_id: int | None = None

    table: ClassVar[str] = "audit_record"
    columns: ClassVar[tuple[str, ...]] = (
        "segment_id",
        "kind",
        "operation",
        "target",
        "outcome",
        "detail",
        "authority",
        "requested_utc",
        "batch_id",
    )

    def values(self) -> tuple[Any, ...]:
        return (
            self.segment_id,
            self.kind,
            self.operation,
            self.target,
            self.outcome,
            self.detail,
            self.authority,
            self.requested_utc,
            self.batch_id,
        )


@dataclass(slots=True)
class GapRow:
    """Persisted evidence that rows are missing, and why."""

    segment_id: int
    kind: str
    dropped_count: int
    reason: str
    detected_utc: str
    stream_id: int | None = None
    first_sequence: int | None = None
    last_sequence: int | None = None
    batch_id: int | None = None

    table: ClassVar[str] = "gap_record"
    columns: ClassVar[tuple[str, ...]] = (
        "segment_id",
        "stream_id",
        "kind",
        "first_sequence",
        "last_sequence",
        "dropped_count",
        "reason",
        "detected_utc",
        "batch_id",
    )

    def values(self) -> tuple[Any, ...]:
        return (
            self.segment_id,
            self.stream_id,
            self.kind,
            self.first_sequence,
            self.last_sequence,
            self.dropped_count,
            self.reason,
            self.detected_utc,
            self.batch_id,
        )


#: The union of row types the writer accepts.
RecordingRow = ValueSampleRow | EventRow | ConnectionRow | AuditRow | GapRow


@dataclass(slots=True)
class SegmentInfo:
    """A recording segment as stored, returned by ``start``/``close``/``status``."""

    id: int
    name: str
    endpoint_url: str
    session_name: str
    started_utc: str
    state: str
    stopped_utc: str | None = None
    close_reason: str = ""
    samples_written: int = 0
    events_written: int = 0
    dropped_total: int = 0


@dataclass(slots=True)
class RecordingStatus:
    """A point-in-time snapshot of a running or closed store."""

    path: str
    state: str
    active: bool
    segment_id: int | None
    samples_written: int
    events_written: int
    dropped_total: int
    gap_count: int
    queued: int
    size_bytes: int
    close_reason: str = ""
    problems: list[str] = field(default_factory=list)
