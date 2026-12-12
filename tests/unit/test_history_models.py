"""History query bounds and the sample/result facts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from opcua_workbench import defaults
from opcua_workbench.models import HistoryQuery, HistoryResult, HistorySample, default_history_query


def test_the_value_count_is_clamped() -> None:
    assert HistoryQuery(num_values=0).normalised().num_values == defaults.MIN_HISTORY_NUM_VALUES
    assert (
        HistoryQuery(num_values=10_000_000).normalised().num_values
        == defaults.MAX_HISTORY_NUM_VALUES
    )


def test_an_unbounded_window_says_so() -> None:
    assert HistoryQuery().window_text() == "no lower bound … no upper bound"
    query = HistoryQuery(start=datetime(2026, 1, 1, tzinfo=UTC))
    assert query.window_text().startswith("2026-01-01T00:00:00+00:00 … no upper bound")


def test_describe_names_the_window_and_the_bound() -> None:
    query = HistoryQuery(num_values=5)
    assert query.describe() == "raw values, no lower bound … no upper bound, at most 5 value(s)"


def test_a_sample_without_a_timestamp_is_named_not_dated() -> None:
    sample = HistorySample("21.5")
    assert sample.line() == "no timestamp = 21.5 (Good)"
    stamped = HistorySample("21.5", source_timestamp=datetime(2026, 1, 1, tzinfo=UTC))
    assert stamped.line() == "2026-01-01T00:00:00+00:00 = 21.5 (Good)"


def test_the_summary_names_non_good_values_and_a_continuation() -> None:
    result = HistoryResult(
        node_id="ns=2;s=Temperature",
        status="Good",
        samples=(HistorySample("1", "Good"), HistorySample("2", "BadNotConnected")),
        continuation=True,
    )
    assert result.count() == 2
    assert result.good_count() == 1
    summary = result.summary()
    assert "2 value(s) read (Good)" in summary
    assert "1 with a non-Good status" in summary
    assert "the server has more values" in summary


def test_the_default_window_is_the_last_hour() -> None:
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    query = default_history_query(now)
    assert query.end == now
    assert query.start == now - timedelta(hours=1)
