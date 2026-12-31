"""The live headless twins (monitor, events): stop conditions and documents (no network)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from opcua_workbench import cli, cli_events, cli_monitor
from opcua_workbench.models import EventRecord, MonitorSample

ENDPOINT = "opc.tcp://127.0.0.1:4840"


def _sample() -> MonitorSample:
    return MonitorSample(
        node_id="ns=2;s=Temperature",
        value_text="21.5",
        status="Good",
        source_timestamp=datetime(2026, 12, 31, 10, 0, tzinfo=UTC),
        received_at=datetime(2026, 12, 31, 10, 0, 1, tzinfo=UTC),
    )


def _event() -> EventRecord:
    return EventRecord(
        event_type="BaseEventType",
        source_name="Server",
        source_node="i=2253",
        message="Demo event 1",
        severity=200,
        event_time=datetime(2026, 12, 31, 10, 0, tzinfo=UTC),
        fields=(("EventType", "BaseEventType"), ("Message", "Demo event 1")),
    )


def test_a_monitor_sample_document_keeps_both_times_and_the_value() -> None:
    document = cli_monitor.sample_document(_sample())
    assert document["node_id"] == "ns=2;s=Temperature"
    assert document["value"] == "21.5"
    assert document["status"] == "Good"
    assert document["source_timestamp"] == "2026-12-31T10:00:00+00:00"
    assert document["received_at"] == "2026-12-31T10:00:01+00:00"
    assert "ns=2;s=Temperature = 21.5 (Good)" in _sample().line()


def test_an_event_document_keeps_the_fields_the_server_sent() -> None:
    document = cli_events.event_document(_event())
    assert document["event_type"] == "BaseEventType"
    assert document["severity"] == 200
    assert document["message"] == "Demo event 1"
    assert document["fields"]["Message"] == "Demo event 1"
    assert "[200] BaseEventType from Server: Demo event 1" in _event().line()


def test_the_monitor_parser_bounds_the_run_and_needs_a_node() -> None:
    parser = cli_monitor.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--endpoint", ENDPOINT])
    args = parser.parse_args(["--endpoint", ENDPOINT, "--node", "ns=2;s=A", "--count", "2"])
    assert args.duration == cli_monitor.DEFAULT_DURATION_S
    assert args.count == 2
    config = cli_monitor.config_from_args(args)
    assert config.publishing_interval_ms >= 50.0
    assert config.sampling_interval_ms >= 50.0


def test_the_events_parser_defaults_to_the_server_object() -> None:
    args = cli_events.build_parser().parse_args(["--endpoint", ENDPOINT])
    assert args.source == cli_events.DEFAULT_SOURCE
    assert args.duration == cli_events.DEFAULT_DURATION_S
    assert args.count is None
    config = cli_events.config_from_args(args)
    assert config.queue_size >= 1


async def test_the_wait_stops_on_the_event_or_on_the_duration() -> None:
    done = asyncio.Event()
    done.set()
    assert await cli_monitor.wait_for_stop(done, 5.0) == "count"
    assert await cli_events.wait_for_stop(done, 0) == "count"

    pending = asyncio.Event()
    assert await cli_monitor.wait_for_stop(pending, 0.01) == "duration"
    assert await cli_events.wait_for_stop(pending, 0.01) == "duration"


async def test_a_zero_or_negative_count_is_refused_before_connecting() -> None:
    args = cli_monitor.build_parser().parse_args(
        ["--endpoint", ENDPOINT, "--node", "ns=2;s=A", "--count", "0"]
    )
    with pytest.raises(cli.CliError) as refused:
        await cli_monitor.run(args)
    assert "--count" in str(refused.value)

    events_args = cli_events.build_parser().parse_args(
        ["--endpoint", ENDPOINT, "--count", "-1"]
    )
    with pytest.raises(cli.CliError) as events_refused:
        await cli_events.run(events_args)
    assert "--count" in str(events_refused.value)
