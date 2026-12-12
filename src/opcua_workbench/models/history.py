"""History query bounds and the samples a raw history read returns.

A sample is one value the server stored, with the timestamps it attached. A value
without a timestamp keeps ``None``; nothing here interpolates a time or invents a
value for a gap.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .. import defaults
from .common import utc_now


@dataclass(slots=True)
class HistoryQuery:
    """One raw history read: a time window and a value bound per node."""

    start: datetime | None = None
    end: datetime | None = None
    num_values: int = defaults.DEFAULT_HISTORY_NUM_VALUES

    def normalised(self) -> HistoryQuery:
        return HistoryQuery(
            start=self.start,
            end=self.end,
            num_values=max(1, min(int(self.num_values), defaults.MAX_HISTORY_NUM_VALUES)),
        )

    def window_text(self) -> str:
        start = self.start.isoformat() if self.start is not None else "no lower bound"
        end = self.end.isoformat() if self.end is not None else "no upper bound"
        return f"{start} … {end}"

    def describe(self) -> str:
        return f"raw values, {self.window_text()}, at most {self.num_values} value(s)"


@dataclass(slots=True)
class HistorySample:
    """One stored value as the server returned it."""

    value_text: str
    status: str = "Good"
    source_timestamp: datetime | None = None
    server_timestamp: datetime | None = None

    def line(self) -> str:
        stamp = self.source_timestamp.isoformat() if self.source_timestamp is not None else "no timestamp"
        return f"{stamp} = {self.value_text} ({self.status})"


@dataclass(slots=True)
class HistoryResult:
    """The outcome of one history read of one node."""

    node_id: str
    status: str
    samples: tuple[HistorySample, ...] = ()
    continuation: bool = False
    problems: tuple[str, ...] = ()
    read_at: datetime = field(default_factory=utc_now)

    def count(self) -> int:
        return len(self.samples)

    def good_count(self) -> int:
        return sum(1 for sample in self.samples if sample.status == "Good")

    def summary(self) -> str:
        text = f"{self.count()} value(s) read ({self.status})"
        if self.count() != self.good_count():
            text += f", {self.count() - self.good_count()} with a non-Good status"
        if self.continuation:
            text += "; the server has more values in this window"
        return text


def default_history_query(now: datetime | None = None) -> HistoryQuery:
    """The window the page starts with: the last hour, up to now."""
    end = now or utc_now()
    return HistoryQuery(start=end - timedelta(hours=1), end=end)
