"""Trend extraction: single numbers in, counts of what was skipped out."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from opcua_workbench.models import HistoryResult, HistorySample
from opcua_workbench.trend import build_trend_series

BASE = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def _sample(text: str, minutes: int | None = 0, status: str = "Good") -> HistorySample:
    stamp = None if minutes is None else BASE + timedelta(minutes=minutes)
    return HistorySample(value_text=text, status=status, source_timestamp=stamp)


def test_single_numbers_are_plotted_in_the_order_given() -> None:
    result = HistoryResult(
        node_id="ns=2;s=HistoryValue",
        status="Good",
        samples=(_sample("3.0", 2), _sample("2.0", 1), _sample("1.0", 0)),
    )
    series = build_trend_series(result)
    assert [point.value for point in series.points] == [3.0, 2.0, 1.0]
    assert series.time_based
    assert series.skipped == 0
    assert series.minimum() == 1.0
    assert series.maximum() == 3.0
    assert series.describe() == "3 of 3 value(s) plotted by time"


def test_a_missing_timestamp_falls_back_to_row_order() -> None:
    result = HistoryResult(
        node_id="ns=2;s=X",
        status="Good",
        samples=(_sample("1.0", 0), _sample("2.0", None)),
    )
    series = build_trend_series(result)
    assert not series.time_based
    assert "in row order (no timestamps)" in series.describe()


def test_values_that_are_not_a_single_number_are_counted_not_guessed() -> None:
    result = HistoryResult(
        node_id="ns=2;s=X",
        status="Good",
        samples=(_sample("1.0", 0), _sample("[1.0, 2.0]", 1), _sample("true", 2), _sample("nan", 3)),
    )
    series = build_trend_series(result)
    assert series.count() == 1
    assert series.skipped == 3
    assert series.problems == (
        "3 sample(s) were not plotted: the value is not a single number.",
    )
    assert "1 of 4 value(s) plotted" in series.describe()


def test_an_empty_read_has_no_series_and_says_so() -> None:
    series = build_trend_series(HistoryResult(node_id="ns=2;s=X", status="Good"))
    assert series.points == ()
    assert series.minimum() is None and series.maximum() is None
    assert series.describe() == "no plottable value in 0 sample(s)"
