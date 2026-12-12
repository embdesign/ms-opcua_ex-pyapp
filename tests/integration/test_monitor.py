"""One user-started subscription against an updating demo server."""

from __future__ import annotations

import asyncio

import pytest

from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.errors import ConnectionFailedError
from opcua_workbench.models import MonitorConfig, MonitorSample
from opcua_workbench.opcua import WorkbenchService

TEMPERATURE = "ns=2;s=Temperature"


async def _connected(tmp_path, model) -> WorkbenchService:
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    await service.connect(ConnectionSettings(endpoint_url=model.endpoint))
    return service


def _config() -> MonitorConfig:
    return MonitorConfig(publishing_interval_ms=200, sampling_interval_ms=100)


async def test_samples_arrive_and_carry_their_status(tmp_path, updating_demo) -> None:
    service = await _connected(tmp_path, updating_demo)
    samples: list[MonitorSample] = []
    received = asyncio.Event()

    def emit(sample: MonitorSample) -> None:
        samples.append(sample)
        received.set()

    try:
        items = await service.start_monitor([TEMPERATURE], _config(), emit)
        assert [item.ok for item in items] == [True]
        assert service.monitor_active

        await asyncio.wait_for(received.wait(), timeout=15)
        first = samples[0]
        assert first.node_id == TEMPERATURE
        assert first.status == "Good"
        assert first.received_at is not None
        float(first.value_text)  # the demo publishes a Double

        await service.stop_monitor()
        assert not service.monitor_active
    finally:
        await service.shutdown()


async def test_a_second_monitor_is_refused(tmp_path, updating_demo) -> None:
    service = await _connected(tmp_path, updating_demo)
    try:
        await service.start_monitor([TEMPERATURE], _config(), lambda sample: None)
        with pytest.raises(ConnectionFailedError, match="already running"):
            await service.start_monitor([TEMPERATURE], _config(), lambda sample: None)
        await service.stop_monitor()
    finally:
        await service.shutdown()


async def test_a_refused_node_is_reported_not_raised(tmp_path, updating_demo) -> None:
    service = await _connected(tmp_path, updating_demo)
    try:
        items = await service.start_monitor(["ns=2;s=DoesNotExist"], _config(), lambda sample: None)
        assert len(items) == 1
        assert items[0].ok is False
        assert items[0].status != "Good"
        await service.stop_monitor()
    finally:
        await service.shutdown()


async def test_disconnect_stops_the_subscription(tmp_path, updating_demo) -> None:
    service = await _connected(tmp_path, updating_demo)
    received = asyncio.Event()
    try:
        await service.start_monitor(
            [TEMPERATURE], _config(), lambda sample: received.set()
        )
        await asyncio.wait_for(received.wait(), timeout=15)
        await service.disconnect()
        assert not service.monitor_active
        assert not service.is_connected
    finally:
        await service.shutdown()
