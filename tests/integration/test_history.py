"""Raw history reads against the demo server's historized Temperature."""

from __future__ import annotations

from datetime import timedelta

import pytest

from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.errors import InvalidNodeIdError
from opcua_workbench.models import HistoryQuery, utc_now
from opcua_workbench.opcua import WorkbenchService

HISTORY_VALUE = "ns=2;s=HistoryValue"


async def _connected(tmp_path, model) -> WorkbenchService:
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    await service.connect(ConnectionSettings(endpoint_url=model.endpoint))
    return service


def _window(minutes: int = 5) -> HistoryQuery:
    now = utc_now()
    return HistoryQuery(start=now - timedelta(minutes=minutes), end=now + timedelta(minutes=1))


def _all_values() -> HistoryQuery:
    """The page default: every stored value, bounded by the value count."""
    return HistoryQuery()


async def test_the_seeded_series_is_returned_with_timestamps(tmp_path, demo_model) -> None:
    service = await _connected(tmp_path, demo_model)
    try:
        result = await service.read_history(HISTORY_VALUE, _all_values())
        assert result.node_id == HISTORY_VALUE
        assert result.status == "Good"
        assert result.count() == 3
        # An unbounded read comes back newest first (verified server behaviour).
        assert [sample.value_text for sample in result.samples] == ["3.0", "2.0", "1.0"]
        assert all(sample.status == "Good" for sample in result.samples)
        assert all(sample.source_timestamp is not None for sample in result.samples)
        assert not result.continuation
    finally:
        await service.shutdown()


async def test_the_value_count_bounds_the_read_and_names_the_continuation(
    tmp_path, demo_model
) -> None:
    service = await _connected(tmp_path, demo_model)
    try:
        query = _all_values()
        query.num_values = 2
        result = await service.read_history(HISTORY_VALUE, query)
        assert result.count() == 2
        # The demo server clips at NumValuesPerNode and returns no continuation
        # point, so the client must call the result bounded, not complete.
        assert any("requested bound" in problem for problem in result.problems)
    finally:
        await service.shutdown()


async def test_a_window_without_values_is_reported_not_invented(tmp_path, demo_model) -> None:
    service = await _connected(tmp_path, demo_model)
    try:
        old = utc_now() - timedelta(days=2)
        query = HistoryQuery(start=old, end=old + timedelta(minutes=1))
        result = await service.read_history(HISTORY_VALUE, query)
        assert result.status == "Good"
        assert result.count() == 0
        assert any("no values in this window" in problem for problem in result.problems)
    finally:
        await service.shutdown()


async def test_a_node_without_history_does_not_read_as_an_empty_history(
    tmp_path, demo_model
) -> None:
    service = await _connected(tmp_path, demo_model)
    try:
        result = await service.read_history("ns=2;s=Speed", _window())
        assert result.count() == 0
        assert result.problems
        assert "does not say whether the node has history" in result.problems[0]
    finally:
        await service.shutdown()


async def test_an_unknown_node_is_refused_before_it_reaches_the_server(
    tmp_path, demo_model
) -> None:
    service = await _connected(tmp_path, demo_model)
    try:
        with pytest.raises(InvalidNodeIdError):
            await service.read_history("not a node id", _window())
    finally:
        await service.shutdown()
