"""Condition-state reads against the demo server: one read, no tracking."""

from __future__ import annotations

import pytest

from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.errors import BrowseError
from opcua_workbench.opcua import WorkbenchService

ALARM = "ns=2;s=DemoAlarm"


async def _connected(tmp_path, model) -> WorkbenchService:
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    await service.connect(ConnectionSettings(endpoint_url=model.endpoint))
    return service


async def test_the_demo_alarm_reports_each_exposed_state(tmp_path, demo_model) -> None:
    service = await _connected(tmp_path, demo_model)
    try:
        (state,) = await service.read_condition_states([ALARM])
        assert state.node_id == ALARM
        assert state.browse_name == "DemoAlarm"
        assert state.acked is False
        assert state.enabled is True
        assert state.retain is False
        # The demo object has no ConfirmedState: named as missing, never guessed.
        assert state.confirmed is None
        assert state.problems == ("ConfirmedState is not exposed by this node.",)
        assert state.exposes_any_state()
    finally:
        await service.shutdown()


async def test_a_node_without_states_exposes_nothing(tmp_path, demo_model) -> None:
    service = await _connected(tmp_path, demo_model)
    try:
        (state,) = await service.read_condition_states(["i=2253"])
        assert state.browse_name == "Server"
        assert not state.exposes_any_state()
        assert len(state.problems) == 4
        assert all("not exposed" in problem for problem in state.problems)
    finally:
        await service.shutdown()


async def test_an_unknown_node_is_refused_not_invented(tmp_path, demo_model) -> None:
    service = await _connected(tmp_path, demo_model)
    try:
        with pytest.raises(BrowseError):
            await service.read_condition_states(["ns=2;s=NoSuchAlarm"])
    finally:
        await service.shutdown()


async def test_reading_a_state_writes_nothing(tmp_path, demo_model) -> None:
    """A second read returns exactly the same facts: nothing was changed."""
    service = await _connected(tmp_path, demo_model)
    try:
        first = (await service.read_condition_states([ALARM]))[0]
        second = (await service.read_condition_states([ALARM]))[0]
        assert first.facts() == second.facts()
        assert first.problems == second.problems
    finally:
        await service.shutdown()
