"""Live-event configuration and the events it produces.

One record is one notification the server sent, kept as the fields the server
filled in. A field the server left empty is reported as *not stated*; nothing
here invents a severity, a source or a time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .. import defaults
from .common import utc_now

#: The standard BaseEventType fields the table always shows.
STANDARD_EVENT_FIELDS = (
    "EventType",
    "SourceName",
    "SourceNode",
    "Time",
    "ReceiveTime",
    "Severity",
    "Message",
    "EventId",
)


@dataclass(slots=True)
class EventConfig:
    """The bounds of one user-started event subscription."""

    publishing_interval_ms: float = defaults.DEFAULT_PUBLISHING_INTERVAL_MS
    queue_size: int = defaults.DEFAULT_EVENT_QUEUE_SIZE
    keep_rows: int = defaults.DEFAULT_EVENT_KEEP_ROWS

    def normalised(self) -> EventConfig:
        return EventConfig(
            publishing_interval_ms=max(
                defaults.MIN_PUBLISHING_INTERVAL_MS,
                min(float(self.publishing_interval_ms), defaults.MAX_PUBLISHING_INTERVAL_MS),
            ),
            queue_size=max(
                defaults.MIN_EVENT_QUEUE_SIZE,
                min(int(self.queue_size), defaults.MAX_EVENT_QUEUE_SIZE),
            ),
            keep_rows=max(
                defaults.MIN_EVENT_KEEP_ROWS, min(int(self.keep_rows), defaults.MAX_EVENT_KEEP_ROWS)
            ),
        )

    def describe(self) -> str:
        return (
            f"publishing {self.publishing_interval_ms:g} ms, "
            f"queue {self.queue_size}, keep {self.keep_rows} row(s)"
        )


@dataclass(slots=True)
class EventRecord:
    """One event notification, with the fields the server actually selected."""

    event_type: str
    source_name: str
    source_node: str
    message: str
    severity: int | None = None
    event_time: datetime | None = None
    received_at: datetime = field(default_factory=utc_now)
    fields: tuple[tuple[str, str], ...] = ()

    def severity_text(self) -> str:
        return "not stated" if self.severity is None else str(self.severity)

    def source_text(self) -> str:
        return self.source_name or self.source_node or "unknown source"

    def line(self) -> str:
        return f"[{self.severity_text()}] {self.event_type} from {self.source_text()}: {self.message}"
