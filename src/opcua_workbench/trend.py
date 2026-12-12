"""Trend series: a view of values the client already read.

A trend is never a second query. This module extracts the single numbers from the
samples of one history read, keeps the order they arrived in, and counts what it
skipped (arrays, structures, unparsable text): a gap is reported, never
interpolated, and a point without a timestamp falls back to row order instead of
inventing a time.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

from .models import HistoryResult, HistorySample


@dataclass(slots=True)
class TrendPoint:
    """One plotted value; ``timestamp`` is ``None`` when the server stated none."""

    value: float
    timestamp: datetime | None = None


@dataclass(slots=True)
class TrendSeries:
    """The plot of one read, plus what could not be plotted."""

    node_id: str
    points: tuple[TrendPoint, ...] = ()
    skipped: int = 0
    time_based: bool = False
    problems: tuple[str, ...] = field(default=())

    def count(self) -> int:
        return len(self.points)

    def minimum(self) -> float | None:
        return min((point.value for point in self.points), default=None)

    def maximum(self) -> float | None:
        return max((point.value for point in self.points), default=None)

    def describe(self) -> str:
        total = self.count() + self.skipped
        if not self.points:
            return f"no plottable value in {total} sample(s)"
        axis = "by time" if self.time_based else "in row order (no timestamps)"
        text = f"{self.count()} of {total} value(s) plotted {axis}"
        if self.skipped:
            text += f"; {self.skipped} skipped (not a single number)"
        return text


def _as_number(sample: HistorySample) -> float | None:
    try:
        value = float(sample.value_text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def build_trend_series(result: HistoryResult) -> TrendSeries:
    """Extract the plottable numbers of one history read, in the order given."""
    points: list[TrendPoint] = []
    skipped = 0
    for sample in result.samples:
        value = _as_number(sample)
        if value is None:
            skipped += 1
            continue
        points.append(TrendPoint(value=value, timestamp=sample.source_timestamp))
    time_based = bool(points) and all(point.timestamp is not None for point in points)
    problems: list[str] = []
    if skipped:
        problems.append(
            f"{skipped} sample(s) were not plotted: the value is not a single number."
        )
    return TrendSeries(
        node_id=result.node_id,
        points=tuple(points),
        skipped=skipped,
        time_based=time_based,
        problems=tuple(problems),
    )


__all__ = ["TrendPoint", "TrendSeries", "build_trend_series"]
