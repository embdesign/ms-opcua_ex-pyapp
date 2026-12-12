"""Headless ``opcua-wb-events`` end to end against the demo server."""

from __future__ import annotations

import asyncio
import json

import pytest_asyncio

from opcua_workbench import cli_events
from opcua_workbench.demo.demo_server import start_demo_server, stop_demo_server


@pytest_asyncio.fixture
async def event_model():
    """Demo server that publishes one event every 300 ms on the Server object."""
    model = await start_demo_server(update_values=False, event_interval=0.3)
    try:
        yield model
    finally:
        await stop_demo_server(model)


def _argv(endpoint, tmp_path, *extra: str) -> list[str]:
    return ["--endpoint", endpoint, "--trust-store", str(tmp_path / "trust.json"), "--quiet", *extra]


async def test_cli_events_prints_events_as_json(event_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(
        cli_events.main,
        _argv(event_model.endpoint, tmp_path, "--count", "1", "--seconds", "15", "--json"),
    )

    assert code == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert lines, "no event was printed"
    payload = json.loads(lines[0])
    assert payload["event_type"] == "BaseEventType"
    assert payload["source_node"] == "i=2253"
    assert "Demo event" in payload["message"]
    # The identity an acknowledgement needs is part of the JSON output.
    assert payload["event_id"]


async def test_cli_events_refreshes_the_conditions_it_subscribed_to(event_model, tmp_path, capsys) -> None:
    # A short publishing interval keeps the refresh events well inside the client's
    # bounded observation window, also when the host is busy.
    code = await asyncio.to_thread(
        cli_events.main,
        _argv(
            event_model.endpoint,
            tmp_path,
            "--refresh",
            "--publishing-interval",
            "200",
            "--seconds",
            "3",
            "--json",
        ),
    )

    captured = capsys.readouterr()
    assert code == 0, captured.err
    documents = [json.loads(line) for line in captured.out.splitlines() if line.strip()]
    refreshes = [entry["condition_refresh"] for entry in documents if "condition_refresh" in entry]
    assert refreshes, captured.out
    assert refreshes[0]["status"] == "passed"
    assert refreshes[0]["refresh_started"] is True
    # The refresh events themselves are ordinary events and are printed too.
    types = {entry["event_type"] for entry in documents if "event_type" in entry}
    assert {"RefreshStartEventType", "RefreshEndEventType"} <= types


async def test_cli_events_reports_an_empty_run(event_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(
        cli_events.main,
        _argv(event_model.endpoint, tmp_path, "--seconds", "0.5", "--min-severity", "60000"),
    )

    assert code == 3
    assert capsys.readouterr().out.strip() == ""


async def test_cli_events_writes_the_same_events_to_a_file(event_model, tmp_path, capsys) -> None:
    """``--output`` is the versioned document of the events the run printed."""
    target = tmp_path / "events.csv"

    code = await asyncio.to_thread(
        cli_events.main,
        _argv(
            event_model.endpoint,
            tmp_path,
            "--count",
            "2",
            "--seconds",
            "15",
            "--output",
            str(target),
        ),
    )

    captured = capsys.readouterr()
    assert code == 0, captured.err
    rows = target.read_text(encoding="utf-8-sig").splitlines()
    assert rows[0].startswith("received_at_utc,")
    assert "condition_node_id" in rows[0]
    assert len(rows) >= 3  # header + the two events counted above
