"""Live-monitor configuration and the samples it produces.

A sample is one notification the server sent, at the time the client received it.
Nothing here infers a value the server did not publish.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .. import defaults
from .common import utc_now


def _clamp_float(value: float, low: float, high: float) -> float:
    return max(low, min(float(value), high))


@dataclass(slots=True)
class MonitorConfig:
    """The bounds of one user-started subscription."""

    publishing_interval_ms: float = defaults.DEFAULT_PUBLISHING_INTERVAL_MS
    sampling_interval_ms: float = defaults.DEFAULT_SAMPLING_INTERVAL_MS
    queue_size: int = defaults.DEFAULT_MONITOR_QUEUE_SIZE
    keep_rows: int = defaults.DEFAULT_MONITOR_KEEP_ROWS

    def normalised(self) -> MonitorConfig:
        return MonitorConfig(
            publishing_interval_ms=_clamp_float(
                self.publishing_interval_ms,
                defaults.MIN_PUBLISHING_INTERVAL_MS,
                defaults.MAX_PUBLISHING_INTERVAL_MS,
            ),
            sampling_interval_ms=_clamp_float(
                self.sampling_interval_ms,
                defaults.MIN_SAMPLING_INTERVAL_MS,
                defaults.MAX_SAMPLING_INTERVAL_MS,
            ),
            queue_size=max(1, min(int(self.queue_size), defaults.MAX_MONITOR_QUEUE_SIZE)),
            keep_rows=max(
                defaults.MIN_MONITOR_KEEP_ROWS, min(int(self.keep_rows), defaults.MAX_MONITOR_KEEP_ROWS)
            ),
        )

    def describe(self) -> str:
        return (
            f"publishing {self.publishing_interval_ms:g} ms, sampling {self.sampling_interval_ms:g} ms, "
            f"queue {self.queue_size}, keep {self.keep_rows} row(s)"
        )


@dataclass(slots=True)
class MonitoredItem:
    """One subscription item, including a server refusal."""

    node_id: str
    ok: bool
    status: str = "Good"
    server_handle: int | None = None

    def label(self) -> str:
        state = "monitored" if self.ok else f"refused ({self.status})"
        return f"{self.node_id}: {state}"


@dataclass(slots=True)
class MonitorSample:
    """One data-change notification."""

    node_id: str
    value_text: str
    status: str = "Good"
    source_timestamp: datetime | None = None
    server_timestamp: datetime | None = None
    received_at: datetime = field(default_factory=utc_now)

    def line(self) -> str:
        return f"{self.node_id} = {self.value_text} ({self.status})"
