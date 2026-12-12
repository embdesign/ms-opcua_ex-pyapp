"""One user-started event subscription against an updating demo server."""

from __future__ import annotations

import asyncio

import pytest
from asyncua.ua.uaerrors import UaStatusCodeError

from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.errors import ConnectionFailedError
from opcua_workbench.models import EventConfig, EventRecord
from opcua_workbench.opcua import WorkbenchService

#: The Server object: the notifier the demo server emits its events from.
SERVER_OBJECT = "i=2253"


async def _connected(tmp_path, model) -> WorkbenchService:
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    await service.connect(ConnectionSettings(endpoint_url=model.endpoint))
    return service


def _config() -> EventConfig:
    return EventConfig(publishing_interval_ms=200, queue_size=10)


async def test_events_arrive_and_carry_their_fields(tmp_path, updating_demo) -> None:
    service = await _connected(tmp_path, updating_demo)
    records: list[EventRecord] = []
    received = asyncio.Event()

    def emit(record: EventRecord) -> None:
        records.append(record)
        received.set()

    try:
        watched = await service.start_events(SERVER_OBJECT, _config(), emit)
        assert watched == SERVER_OBJECT
        assert service.events_active

        await asyncio.wait_for(received.wait(), timeout=20)
        first = records[0]
        assert first.message.startswith("Demo event")
        assert first.severity in {100, 200, 300}
        assert first.source_name == "Server"
        assert first.event_type != "not stated"
        assert first.received_at is not None
        fields = dict(first.fields)
        assert "Message" in fields and "Severity" in fields

        await service.stop_events()
        assert not service.events_active
    finally:
        await service.shutdown()


async def test_a_second_event_subscription_is_refused(tmp_path, updating_demo) -> None:
    service = await _connected(tmp_path, updating_demo)
    try:
        await service.start_events(SERVER_OBJECT, _config(), lambda record: None)
        with pytest.raises(ConnectionFailedError, match="already running"):
            await service.start_events(SERVER_OBJECT, _config(), lambda record: None)
        await service.stop_events()
    finally:
        await service.shutdown()


async def test_a_node_that_is_no_notifier_is_refused_with_its_status(
    tmp_path, updating_demo
) -> None:
    """The server refuses a node without SubscribeToEvents; nothing is left behind."""
    service = await _connected(tmp_path, updating_demo)
    try:
        with pytest.raises(UaStatusCodeError) as raised:
            await service.start_events("ns=2;s=Temperature", _config(), lambda record: None)
        assert raised.value.code is not None
        assert not service.events_active
    finally:
        await service.shutdown()


async def test_disconnect_stops_the_event_subscription(tmp_path, updating_demo) -> None:
    service = await _connected(tmp_path, updating_demo)
    received = asyncio.Event()
    try:
        await service.start_events(SERVER_OBJECT, _config(), lambda record: received.set())
        await asyncio.wait_for(received.wait(), timeout=20)
        await service.disconnect()
        assert not service.events_active
        assert not service.is_connected
    finally:
        await service.shutdown()
