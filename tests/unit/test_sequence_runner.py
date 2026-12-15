"""The sequence runner: order, one send each, gate release in finally, no retry."""

from __future__ import annotations

import asyncio

import pytest

from opcua_workbench.errors import SequenceError
from opcua_workbench.models import (
    CallOutcome,
    CallPreview,
    CallResult,
    NodeAttribute,
    NodeDetails,
    WriteAuthority,
    WriteOutcome,
    WritePreview,
    WriteResult,
)
from opcua_workbench.opcua.sequence_runner import FAILED, PASSED, SKIPPED, run_sequence
from opcua_workbench.sequence_document import SEQUENCE_FORMAT, parse_sequence


class FakeService:
    """A service whose reads and sends are recorded; nothing leaves this process."""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = dict(values or {})
        self.calls: list[tuple[str, str, list[str]]] = []
        self.writes: list[tuple[str, str]] = []
        self.fail_call: set[str] = set()
        self.fail_write: set[str] = set()
        self.unreadable: set[str] = set()

    async def read_node_details(self, node_id: str) -> NodeDetails:
        if node_id in self.unreadable:
            # The reader appends a Value row only when the read failed.
            return NodeDetails(
                node_id=node_id,
                attributes=[NodeAttribute(name="Value", value="", status="BadNodeIdUnknown")],
            )
        return NodeDetails(node_id=node_id, value_text=self.values.get(node_id, ""))

    async def call_preview(self, object_id: str, method_id: str, arguments=None) -> CallPreview:
        return CallPreview(
            object_id=object_id,
            method_id=method_id,
            argument_types=tuple("String" for _ in (arguments or [])),
            argument_names=tuple("arg" for _ in (arguments or [])),
            argument_texts=tuple(arguments or []),
        )

    async def invoke_method(self, preview: CallPreview, *, authorization: WriteAuthority) -> CallResult:
        self.calls.append((preview.object_id, preview.method_id, list(preview.argument_texts)))
        if preview.method_id in self.fail_call:
            return CallResult(
                object_id=preview.object_id,
                method_id=preview.method_id,
                outcome=CallOutcome.REFUSED,
                status="BadUserAccessDenied",
            )
        return CallResult(
            object_id=preview.object_id,
            method_id=preview.method_id,
            outcome=CallOutcome.CALLED,
            status="Good",
            outputs=("ok",),
        )

    async def write_preview(self, node_id: str, text: str) -> WritePreview:
        return WritePreview(
            node_id=node_id,
            data_type_name="Double",
            data_type_id=11,
            value_rank=-1,
            typed_name="Double",
            new_text=text,
            current_text=self.values.get(node_id, ""),
        )

    async def write_node_value(self, preview: WritePreview, *, authorization: WriteAuthority) -> WriteResult:
        self.writes.append((preview.node_id, preview.new_text))
        if preview.node_id in self.fail_write:
            return WriteResult(
                node_id=preview.node_id,
                outcome=WriteOutcome.REFUSED,
                status="BadUserAccessDenied",
                sent_text=preview.new_text,
            )
        self.values[preview.node_id] = preview.new_text
        return WriteResult(
            node_id=preview.node_id,
            outcome=WriteOutcome.WRITTEN,
            status="Good",
            sent_text=preview.new_text,
            read_back_text=preview.new_text,
            matches=True,
        )


def _authority() -> WriteAuthority:
    return WriteAuthority("test:unit", "sequence runner tests")


def _gate_document(*, steps=None, gate=None, prerequisites=None) -> dict:
    return {
        "format": SEQUENCE_FORMAT,
        "version": 1,
        "name": "unit",
        "inputs": {"setpoint": "ns=2;s=Setpoint", "level": "12.5"},
        "preconditions": prerequisites or [],
        "gate": gate
        if gate is not None
        else {
            "on": {"kind": "call", "id": "acquire", "node_id": "o", "method_node_id": "lock-on"},
            "off": {"kind": "call", "id": "release", "node_id": "o", "method_node_id": "lock-off"},
        },
        "steps": steps
        if steps is not None
        else [
            {"kind": "delay", "id": "wait", "seconds": 2},
            {"kind": "write", "id": "set", "node_id": "${setpoint}", "value": "${level}"},
            {"kind": "expect", "id": "check", "node_id": "${setpoint}", "expected": "${level}"},
        ],
    }


class Sleep:
    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def _run(service, document, sleep=None):
    return asyncio.run(
        run_sequence(
            service,
            parse_sequence(document),
            authorization=_authority(),
            sleep=sleep or Sleep(),
        )
    )


def test_a_healthy_run_takes_the_gate_writes_expects_and_releases_the_gate() -> None:
    service = FakeService({"ns=2;s=Setpoint": "10"})
    sleep = Sleep()

    run = _run(service, _gate_document(), sleep)

    assert run.ok is True
    assert sleep.waits == [2.0]
    assert service.writes == [("ns=2;s=Setpoint", "12.5")]
    # gate on, gate off — and nothing else called twice
    assert [method for _o, method, _a in service.calls] == ["lock-on", "lock-off"]
    assert run.gate_acquired is True and run.gate_released is True
    assert "passed" in run.describe()
    assert any(line.startswith("PASSED") for line in run.lines())


def test_a_failed_step_aborts_the_run_and_the_gate_is_still_released() -> None:
    service = FakeService({"ns=2;s=Setpoint": "10"})
    service.fail_write.add("ns=2;s=Setpoint")
    document = _gate_document(
        steps=[
            {"kind": "write", "id": "set", "node_id": "${setpoint}", "value": "${level}"},
            {"kind": "delay", "id": "never", "seconds": 5},
        ]
    )
    sleep = Sleep()

    run = _run(service, document, sleep)

    assert run.ok is False
    assert sleep.waits == [], "the step after the failure must not run"
    assert [report.step_id for report in run.reports] == ["acquire", "set", "release"]
    assert [report.status for report in run.reports] == [PASSED, FAILED, PASSED]
    assert run.gate_released is True
    assert any("remaining steps were not run" in note for note in run.notes)


def test_a_precondition_failure_stops_before_the_gate_is_taken() -> None:
    service = FakeService({"ns=2;s=Setpoint": "3"})
    document = _gate_document(
        prerequisites=[{"kind": "assert", "id": "ready", "node_id": "${setpoint}", "expected": 10}]
    )

    run = _run(service, document)

    assert run.ok is False
    assert service.calls == [], "no gate was taken and nothing was called"
    assert service.writes == []
    assert run.reports[0].step_id == "ready" and run.reports[0].status == FAILED
    assert "before the gate was taken" in run.notes[0]


def test_an_optional_precondition_that_fails_does_not_stop_the_run() -> None:
    service = FakeService({"ns=2;s=Setpoint": "3"})
    document = _gate_document(
        prerequisites=[
            {"kind": "assert", "id": "nice", "node_id": "${setpoint}", "expected": 99, "optional": True}
        ]
    )

    run = _run(service, document)

    assert run.ok is True
    assert [method for _o, method, _a in service.calls] == ["lock-on", "lock-off"]


def test_a_gate_that_cannot_be_taken_runs_no_step_and_is_not_released() -> None:
    service = FakeService({"ns=2;s=Setpoint": "10"})
    service.fail_call.add("lock-on")

    run = _run(service, _gate_document())

    assert run.ok is False
    assert run.gate_acquired is False
    assert run.gate_released is None
    assert service.writes == []
    assert [report.step_id for report in run.reports] == ["acquire"]


def test_a_failing_gate_release_is_reported_not_hidden() -> None:
    service = FakeService({"ns=2;s=Setpoint": "10"})
    service.fail_call.add("lock-off")

    run = _run(service, _gate_document())

    assert run.gate_released is False
    assert "gate release failed" in run.gate_problem
    assert run.ok is False
    assert any(line.startswith("GATE") for line in run.lines())


def test_an_optional_expectation_is_skipped_not_passed() -> None:
    service = FakeService({"ns=2;s=Setpoint": "10"})
    document = _gate_document(
        steps=[
            {
                "kind": "expect",
                "id": "maybe",
                "node_id": "${setpoint}",
                "expected": "99",
                "optional": True,
            }
        ]
    )

    run = _run(service, document)

    report = next(report for report in run.reports if report.step_id == "maybe")
    assert report.status is SKIPPED
    assert run.ok is True, "an unmet optional expectation does not fail the run"


def test_a_tolerance_compares_numbers_and_text_compares_exactly() -> None:
    service = FakeService({"ns=2;s=Setpoint": "12.52"})
    document = _gate_document(
        steps=[
            {
                "kind": "expect",
                "id": "close",
                "node_id": "${setpoint}",
                "expected": "12.5",
                "tolerance": 0.05,
            },
            {
                "kind": "expect",
                "id": "exact",
                "node_id": "${setpoint}",
                "expected": "12.5",
            },
        ]
    )

    run = _run(service, document)

    statuses = {report.step_id: report.status for report in run.reports}
    assert statuses["close"] == PASSED
    assert statuses["exact"] == FAILED, "without a tolerance the text must match exactly"
    assert run.gate_released is True


def test_calls_in_the_body_are_sent_once_with_substituted_arguments() -> None:
    service = FakeService({})
    document = _gate_document(
        steps=[
            {
                "kind": "call",
                "id": "bump",
                "node_id": "ns=2;s=Line1",
                "method_node_id": "ns=2;s=AddToSetpoint",
                "arguments": ["${level}"],
            }
        ]
    )

    run = _run(service, document)

    assert run.ok is True
    body = [call for call in service.calls if call[1] == "ns=2;s=AddToSetpoint"]
    assert body == [("ns=2;s=Line1", "ns=2;s=AddToSetpoint", ["12.5"])]


def test_a_cancelled_run_still_attempts_to_release_the_gate() -> None:
    service = FakeService({"ns=2;s=Setpoint": "10"})
    calls: list[str] = []

    original = service.invoke_method

    async def cancelling(preview, *, authorization):
        calls.append(preview.method_id)
        if preview.method_id == "lock-on":
            return await original(preview, authorization=authorization)
        raise asyncio.CancelledError()

    # The delay is cancelled: the finally block must still attempt the gate release.
    async def cancelled_sleep(_seconds: float) -> None:
        raise asyncio.CancelledError()

    service.invoke_method = cancelling  # type: ignore[method-assign]
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            run_sequence(
                service,
                parse_sequence(_gate_document()),
                authorization=_authority(),
                sleep=cancelled_sleep,
            )
        )
    assert "lock-off" in calls, "the gate release was attempted after cancellation"
    assert calls.count("lock-on") == 1, "the gate was taken once, before the cancellation"


def test_require_authority_refuses_a_missing_one() -> None:
    from opcua_workbench.opcua.sequence_runner import require_authority

    with pytest.raises(SequenceError):
        require_authority("operator-dialog")  # type: ignore[arg-type]
    assert require_authority(_authority()).source == "test:unit"
