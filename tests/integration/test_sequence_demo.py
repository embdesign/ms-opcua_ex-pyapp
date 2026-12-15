"""A sequence run against the demo server, through the one write path."""

from __future__ import annotations

import pytest

from opcua_workbench.config import ConnectionSettings
from opcua_workbench.errors import SequenceError
from opcua_workbench.models import WriteAuthority
from opcua_workbench.sequence_document import SEQUENCE_FORMAT, parse_sequence


def _document() -> dict:
    return {
        "format": SEQUENCE_FORMAT,
        "version": 1,
        "name": "demo setpoint",
        "inputs": {"level": 12.5},
        "preconditions": [
            {
                "kind": "assert",
                "id": "setpoint-readable",
                "node_id": "ns=2;s=Setpoint",
                "expected": 10,
            }
        ],
        "steps": [
            {"kind": "write", "id": "set", "node_id": "ns=2;s=Setpoint", "value": "${level}"},
            {
                "kind": "expect",
                "id": "read-back",
                "node_id": "ns=2;s=Setpoint",
                "expected": "${level}",
                "tolerance": 0.05,
            },
            {
                "kind": "call",
                "id": "bump",
                "node_id": "ns=2;s=Line1",
                "method_node_id": "ns=2;s=AddToSetpoint",
                "arguments": ["1.5"],
            },
            {
                "kind": "expect",
                "id": "after-call",
                "node_id": "ns=2;s=Setpoint",
                "expected": "14.0",
                "tolerance": 0.001,
            },
        ],
    }


async def _connected(service, demo_model):
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    return service


async def test_a_sequence_writes_expects_and_calls_against_the_demo_server(
    service, demo_model
) -> None:
    await _connected(service, demo_model)

    run = await service.run_sequence(
        parse_sequence(_document()),
        authorization=WriteAuthority("test:integration", "sequence run"),
    )

    assert run.ok is True, run.describe()
    assert [report.step_id for report in run.reports] == ["set", "read-back", "bump", "after-call"]
    assert all(report.status == "passed" for report in run.reports)
    detail = next(report.detail for report in run.reports if report.step_id == "after-call")
    assert "Setpoint is 14.0" in detail


async def test_a_wrong_precondition_stops_the_run_before_it_writes_anything(
    service, demo_model
) -> None:
    await _connected(service, demo_model)
    document = _document()
    document["preconditions"] = [
        {"kind": "assert", "id": "ready", "node_id": "ns=2;s=Setpoint", "expected": 999}
    ]

    run = await service.run_sequence(
        parse_sequence(document),
        authorization=WriteAuthority("test:integration", "sequence run"),
    )

    assert run.ok is False
    assert run.reports[0].step_id == "ready"
    assert "before the gate was taken" in run.notes[0]
    # The value was never touched by the refused run (a good read puts it in value_text).
    details = await service.read_node_details("ns=2;s=Setpoint")
    assert float(details.value_text) == 10.0


async def test_a_second_concurrent_run_is_refused(service, demo_model) -> None:
    await _connected(service, demo_model)
    service._sequence_running = True
    try:
        with pytest.raises(SequenceError) as excinfo:
            await service.run_sequence(
                parse_sequence(_document()),
                authorization=WriteAuthority("test:integration", "sequence run"),
            )
        assert "already running" in str(excinfo.value)
    finally:
        service._sequence_running = False
