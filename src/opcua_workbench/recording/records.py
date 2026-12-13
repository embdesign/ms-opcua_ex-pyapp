"""Row records: what the writer stores, already separate from live objects.

A row is plain data (strings and integers), so it can be written after the widget
that produced it is gone and never carries an asyncua object or a Qt item. Values
and messages are stringified by the caller **before** any GUI truncation, and the
redaction pass runs here before the row reaches the store.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

#: Keys that must never be recorded, whatever a caller passes.
_SECRET_KEYS = ("password", "private_key", "private-key", "secret", "token")


def redact_row(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop credential-shaped keys from a row payload (defence in depth)."""
    return {
        key: value
        for key, value in payload.items()
        if not any(marker in key.lower() for marker in _SECRET_KEYS)
    }


@dataclass(slots=True)
class ValueRow:
    """One observed value, as text, with the timestamps it carried."""

    session: str
    node_id: str
    value_text: str
    received_ns: int
    status: str = "Good"
    source_ns: int | None = None
    server_ns: int | None = None

    table = "value_samples"

    def to_tuple(self) -> tuple[Any, ...]:
        return (
            self.session,
            self.node_id,
            self.value_text,
            self.status,
            self.source_ns,
            self.server_ns,
            self.received_ns,
        )


@dataclass(slots=True)
class EventRow:
    """One event notification with every field the server filled in."""

    session: str
    event_type: str
    source_name: str
    source_node: str
    message: str
    received_ns: int
    severity: int | None = None
    event_ns: int | None = None
    fields: tuple[tuple[str, str], ...] = ()

    table = "events"

    def fields_json(self) -> str:
        return json.dumps(redact_row(dict(self.fields)), sort_keys=True)

    def to_tuple(self) -> tuple[Any, ...]:
        return (
            self.session,
            self.event_type,
            self.source_name,
            self.source_node,
            self.severity,
            self.message,
            self.event_ns,
            self.received_ns,
            self.fields_json(),
        )


@dataclass(slots=True)
class TransitionRow:
    """A connection-state change of one session."""

    session: str
    state: str
    endpoint: str
    at_ns: int

    table = "transitions"

    def to_tuple(self) -> tuple[Any, ...]:
        return (self.session, self.state, self.endpoint, self.at_ns)


@dataclass(slots=True)
class AuditRow:
    """The outcome of one operator action (never a credential)."""

    session: str
    operation: str
    outcome: str
    at_ns: int
    detail: str = ""

    table = "audits"

    def to_tuple(self) -> tuple[Any, ...]:
        return (self.session, self.operation, self.outcome, self.detail, self.at_ns)


@dataclass(slots=True)
class GapRow:
    """Evidence that rows were dropped before they could be written."""

    at_ns: int
    dropped: int
    reason: str = "queue full (drop newest)"
    extra: dict[str, Any] = field(default_factory=dict)


#: The column list each table's ``INSERT`` uses (kept beside the row records).
COLUMNS: dict[str, tuple[str, ...]] = {
    ValueRow.table: (
        "session",
        "node_id",
        "value_text",
        "status",
        "source_ns",
        "server_ns",
        "received_ns",
    ),
    EventRow.table: (
        "session",
        "event_type",
        "source_name",
        "source_node",
        "severity",
        "message",
        "event_ns",
        "received_ns",
        "fields",
    ),
    TransitionRow.table: ("session", "state", "endpoint", "at_ns"),
    AuditRow.table: ("session", "operation", "outcome", "detail", "at_ns"),
}

__all__ = [
    "COLUMNS",
    "AuditRow",
    "EventRow",
    "GapRow",
    "TransitionRow",
    "ValueRow",
    "redact_row",
]
