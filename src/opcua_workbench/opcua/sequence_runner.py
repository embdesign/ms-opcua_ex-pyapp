"""Run a sequence document against one session, device-neutrally.

The runner names no lock, no vendor and no product: a document says which methods
to call, which values to write and what it expects, and this module does exactly
that, in order, **once each**. Every write and call goes through the one write path
with the authority the caller supplied, so a sequence can never grow a private send.

The rules a run keeps:

* Preconditions are read first; a failing one stops the run before the gate is taken.
* The gate (`on`) is taken before the body, verified if the document asks, and
  released (`off`) in a ``finally`` — including after a failure and after a
  cancellation — with the release outcome reported, never hidden.
* The first failed step aborts the run; nothing is retried and nothing is rolled back.
* An ``optional`` expectation that does not match is reported as *skipped* with its
  reason, not as passed.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from ..errors import SequenceError
from ..models import WriteAuthority
from ..sequence_document import Gate, SequenceDocument, Step, substitute

PASSED = "passed"
FAILED = "failed"
SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class StepReport:
    """What one step did, in words an operator can check against the device."""

    step_id: str
    kind: str
    status: str
    detail: str

    @property
    def ok(self) -> bool:
        return self.status in (PASSED, SKIPPED)


@dataclass(frozen=True, slots=True)
class SequenceRun:
    """The whole run: every step, the gate and what could not be done."""

    name: str
    reports: tuple[StepReport, ...] = ()
    gate_acquired: bool | None = None
    gate_released: bool | None = None
    gate_problem: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        gate_ok = self.gate_acquired is not False and self.gate_released is not False
        return gate_ok and all(report.ok for report in self.reports)

    @property
    def failed(self) -> tuple[StepReport, ...]:
        return tuple(report for report in self.reports if report.status == FAILED)

    def describe(self) -> str:
        parts = [f"Sequence {self.name!r}: {'passed' if self.ok else 'did not pass'}"]
        parts.append(f"{len(self.reports)} step(s) reported")
        if self.gate_acquired is not None:
            parts.append("gate taken" if self.gate_acquired else "gate not taken")
        if self.gate_released is not None:
            parts.append("gate released" if self.gate_released else "gate release FAILED")
        if self.gate_problem:
            parts.append(self.gate_problem)
        parts.extend(self.notes)
        return "; ".join(parts) + "."

    def lines(self) -> list[str]:
        """One line per step, for a log or a report."""
        lines = [
            f"{report.status.upper():7} {report.step_id} [{report.kind}] {report.detail}".rstrip()
            for report in self.reports
        ]
        if self.gate_problem:
            lines.append(f"GATE    {self.gate_problem}")
        return lines


#: Built-in data type ids that compare as numbers (SByte .. Double).
_NUMERIC_TYPES = frozenset({2, 3, 4, 5, 6, 7, 8, 9, 10, 11})


async def _matches(
    service: Any, node_id: str, actual: str, expected: str, tolerance: float | None
) -> tuple[bool, str]:
    """Compare by the node's *own* type, never by guessing from the text.

    A numeric node is compared as numbers (``10`` and ``10.0`` are the same value on a
    Double, and a tolerance widens the comparison); any other node is compared as
    exact text, so a String ``10`` never matches ``10.0``. The type comes from
    ``write_preview``, which only reads.
    """
    preview = await service.write_preview(node_id, expected)
    if not preview.problem and preview.data_type_id in _NUMERIC_TYPES:
        try:
            difference = abs(float(actual) - float(expected))
        except (TypeError, ValueError):
            return False, "the value is not a number the expectation can compare with"
        limit = tolerance if tolerance is not None else 0.0
        return difference <= limit, ""
    if preview.problem:
        return (
            actual.strip() == expected.strip(),
            f"the expectation did not type for this node ({preview.problem}); compared as text",
        )
    return actual.strip() == expected.strip(), ""


async def _value_text(service: Any, node_id: str) -> tuple[str, str]:
    """The node's current Value as text, plus a problem text when it could not be read.

    ``read_node_details`` puts a good Value in ``value_text`` and appends a
    ``Value`` row with its StatusCode only when the read failed, so a failed read is
    reported here rather than mistaken for an empty string.
    """
    details = await service.read_node_details(node_id)
    for attribute in details.attributes:
        if attribute.name == "Value":
            return "", f"the value could not be read ({attribute.status})"
    return str(details.value_text), ""


async def _call_step(
    service: Any, step: Step, values: dict[str, str], authorization: WriteAuthority
) -> StepReport:
    """One method call through the single write path (no retry, no rollback)."""
    node_id = substitute(step.node_id, values)
    method_id = substitute(step.method_node_id, values)
    arguments = [substitute(item, values) for item in step.arguments]
    preview = await service.call_preview(node_id, method_id, arguments)
    if not preview.can_send:
        return StepReport(step.id, step.kind, FAILED, f"the call was not sent: {preview.problem}")
    result = await service.invoke_method(preview, authorization=authorization)
    return StepReport(step.id, step.kind, PASSED if result.called else FAILED, result.describe())


async def _write_step(
    service: Any, step: Step, values: dict[str, str], authorization: WriteAuthority
) -> StepReport:
    node_id = substitute(step.node_id, values)
    text = substitute(step.value, values)
    preview = await service.write_preview(node_id, text)
    if not preview.can_send:
        return StepReport(step.id, step.kind, FAILED, f"the value was not sent: {preview.problem}")
    result = await service.write_node_value(preview, authorization=authorization)
    return StepReport(step.id, step.kind, PASSED if result.wrote else FAILED, result.describe())


async def _expect_step(service: Any, step: Step, values: dict[str, str]) -> StepReport:
    node_id = substitute(step.node_id, values)
    expected = substitute(step.expected, values)
    actual, problem = await _value_text(service, node_id)
    if problem:
        if step.expect_failure:
            return StepReport(step.id, step.kind, SKIPPED, f"optional and {problem}")
        return StepReport(step.id, step.kind, FAILED, problem)
    matched, note = await _matches(service, node_id, actual, expected, step.tolerance)
    if matched:
        suffix = f" ({note})" if note else ""
        return StepReport(step.id, step.kind, PASSED, f"{node_id} is {actual}{suffix}")
    detail = f"{node_id} is {actual}, expected {expected}"
    if step.tolerance is not None:
        detail += f" ±{step.tolerance:g}"
    if note:
        detail += f" ({note})"
    if step.expect_failure:
        return StepReport(step.id, step.kind, SKIPPED, f"optional expectation not met: {detail}")
    return StepReport(step.id, step.kind, FAILED, detail)


async def _precondition(
    service: Any, document: SequenceDocument, values: dict[str, str]
) -> StepReport | None:
    """The first failing precondition, or ``None`` when they all hold."""
    for condition in document.preconditions:
        node_id = substitute(condition.node_id, values)
        expected = substitute(condition.expected, values)
        actual, problem = await _value_text(service, node_id)
        if problem:
            if condition.optional:
                continue
            return StepReport(condition.id, "precondition", FAILED, problem)
        matched, _note = await _matches(service, node_id, actual, expected, None)
        if not matched:
            if condition.optional:
                continue
            return StepReport(
                condition.id,
                "precondition",
                FAILED,
                f"{node_id} is {actual}, expected {expected}",
            )
    return None


async def run_sequence(
    service: Any,
    document: SequenceDocument,
    *,
    values: dict[str, str] | None = None,
    authorization: WriteAuthority,
    sleep: Any = None,
) -> SequenceRun:
    """Run the document once: preconditions, gate, steps, then release the gate.

    ``sleep`` is injected (default: ``asyncio.sleep``) so a test drives a ``delay``
    without waiting for it.
    """
    pause = sleep or asyncio.sleep
    resolved = document.resolve(values)
    reports: list[StepReport] = []
    notes: list[str] = []

    failed_precondition = await _precondition(service, document, resolved)
    if failed_precondition is not None:
        reports.append(failed_precondition)
        notes.append("the run stopped before the gate was taken")
        return SequenceRun(name=document.name, reports=tuple(reports), notes=tuple(notes))

    gate: Gate = document.gate
    acquired: bool | None = None
    released: bool | None = None
    gate_problem = ""
    gate_attempted = False
    try:
        if gate.on is not None:
            gate_attempted = True
            on_report = await _call_step(service, gate.on, resolved, authorization)
            reports.append(on_report)
            acquired = on_report.status == PASSED
            if not acquired:
                notes.append("the gate could not be taken, so no step was run")
                return SequenceRun(
                    name=document.name,
                    reports=tuple(reports),
                    gate_acquired=acquired,
                    gate_released=None,
                    notes=tuple(notes),
                )
        if gate.verify is not None:
            verify_report = await _call_step(service, gate.verify, resolved, authorization)
            reports.append(verify_report)
            if verify_report.status != PASSED:
                notes.append("the gate could not be verified, so no step was run")
                return SequenceRun(
                    name=document.name,
                    reports=tuple(reports),
                    gate_acquired=acquired,
                    gate_released=None,
                    notes=tuple(notes),
                )
        for step in document.steps:
            if step.kind == "delay":
                await pause(step.seconds)
                reports.append(StepReport(step.id, step.kind, PASSED, f"waited {step.seconds:g} s"))
                continue
            if step.kind == "call":
                report = await _call_step(service, step, resolved, authorization)
            elif step.kind == "write":
                report = await _write_step(service, step, resolved, authorization)
            else:
                report = await _expect_step(service, step, resolved)
            reports.append(report)
            if report.status == FAILED:
                notes.append(f"step {step.id!r} failed; the remaining steps were not run")
                break
    finally:
        if gate_attempted and gate.off is not None:
            try:
                release_report = await asyncio.shield(
                    _call_step(service, gate.off, resolved, authorization)
                )
            except asyncio.CancelledError:
                released = False
                gate_problem = "the gate release was cancelled; the lock may still be held"
                raise
            except Exception as exc:  # a release failure must be reported, never swallowed
                released = False
                gate_problem = f"the gate release failed: {exc}"
            else:
                reports.append(release_report)
                released = release_report.status == PASSED
                if not released:
                    gate_problem = f"the gate release failed: {release_report.detail}"

    return SequenceRun(
        name=document.name,
        reports=tuple(reports),
        gate_acquired=acquired,
        gate_released=released,
        gate_problem=gate_problem,
        notes=tuple(notes),
    )


def require_authority(authorization: WriteAuthority) -> WriteAuthority:
    """Refuse a run that does not name who asked for it (defence in depth)."""
    if not isinstance(authorization, WriteAuthority):
        raise SequenceError("A sequence run needs a named WriteAuthority.")
    return authorization


__all__ = [
    "FAILED",
    "PASSED",
    "SKIPPED",
    "SequenceRun",
    "StepReport",
    "require_authority",
    "run_sequence",
]
