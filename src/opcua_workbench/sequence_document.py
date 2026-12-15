"""Sequence documents: an operator-written script of steps over one session.

A sequence document is pure data. This module parses and validates it and can
describe what it would do — **dry run** — without a client, a subscription or a
contact of any kind. Running it is the runner's job, and the runner sends every
value and call through the one write path.

The document names only what this build can actually do. A step kind, a gate
feature or a browse-path form that is not implemented is refused **by name** when
the document is read, never skipped quietly at run time.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import SequenceError

SEQUENCE_FORMAT = "opcua-workbench-sequence"
SEQUENCE_VERSION = 1

#: Step kinds this build can run.
STEP_KINDS = ("call", "delay", "write", "expect")
#: Gate features this build can run.
GATE_KINDS = ("on", "off", "verify")
#: Gate features a document may mention but this build refuses.
UNSUPPORTED_GATE_KEYS = ("keepalive", "every_s")

_INPUT_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True, slots=True)
class Precondition:
    """A fact that must hold before a sequence starts (never sent, only read)."""

    id: str
    node_id: str
    expected: str
    optional: bool = False

    def describe(self, values: dict[str, str]) -> str:
        node = substitute(self.node_id, values)
        expected = substitute(self.expected, values)
        suffix = " (optional)" if self.optional else ""
        return f"assert {node} == {expected}{suffix}"


@dataclass(frozen=True, slots=True)
class Step:
    """One step of a sequence, already validated but not yet substituted."""

    id: str
    kind: str
    node_id: str = ""
    method_node_id: str = ""
    method_name: str = ""
    value: str = ""
    expected: str = ""
    arguments: tuple[str, ...] = ()
    seconds: float = 0.0
    tolerance: float | None = None
    expect_failure: bool = False

    def describe(self, values: dict[str, str]) -> str:
        label = f"{self.id} [{self.kind}]"
        if self.kind == "delay":
            return f"{label} wait {self.seconds:g} s"
        if self.kind == "call":
            method = self.method_node_id or self.method_name
            arguments = ""
            if self.arguments:
                rendered = ", ".join(substitute(item, values) for item in self.arguments)
                arguments = f" with {rendered}"
            return f"{label} call {substitute(method, values)} on {substitute(self.node_id, values)}{arguments}"
        if self.kind == "write":
            return (
                f"{label} write {substitute(self.value, values)} to "
                f"{substitute(self.node_id, values)}"
            )
        if self.kind == "expect":
            tolerance = f" ±{self.tolerance:g}" if self.tolerance is not None else ""
            mode = "may fail" if self.expect_failure else "must match"
            return (
                f"{label} expect {substitute(self.node_id, values)} == "
                f"{substitute(self.expected, values)}{tolerance} ({mode})"
            )
        return f"{label} {self.kind}"


@dataclass(frozen=True, slots=True)
class Gate:
    """The lock the sequence holds while it runs; ``off`` is released in ``finally``."""

    on: Step | None = None
    off: Step | None = None
    verify: Step | None = None

    def describe(self, values: dict[str, str]) -> list[str]:
        lines: list[str] = []
        if self.on is not None:
            lines.append("gate on: " + self.on.describe(values))
        if self.verify is not None:
            lines.append("gate verify: " + self.verify.describe(values))
        if self.off is not None:
            lines.append("gate off (always, even after a failure): " + self.off.describe(values))
        return lines


@dataclass(frozen=True, slots=True)
class SequenceDocument:
    """A parsed sequence, with its inputs as the document declared them."""

    name: str
    description: str = ""
    inputs: dict[str, str] = field(default_factory=dict)
    preconditions: tuple[Precondition, ...] = ()
    gate: Gate = field(default_factory=Gate)
    steps: tuple[Step, ...] = ()

    @property
    def has_gate(self) -> bool:
        return self.gate.on is not None or self.gate.off is not None

    def resolve(self, values: dict[str, str] | None = None) -> dict[str, str]:
        """The document defaults overlaid with the operator's values."""
        merged = dict(self.inputs)
        for key, value in (values or {}).items():
            if key not in merged:
                raise SequenceError(f"This sequence declares no input {key!r}.")
            merged[key] = str(value)
        return merged

    def dry_run(self, values: dict[str, str] | None = None) -> list[str]:
        """What this sequence would do, in words — sends nothing and needs no session."""
        merged = self.resolve(values)
        lines = [f"Sequence {self.name!r} ({len(self.steps)} step(s)) would:"]
        for precondition in self.preconditions:
            lines.append("  precondition: " + precondition.describe(merged))
        lines.extend("  " + line for line in self.gate.describe(merged))
        for index, step in enumerate(self.steps, start=1):
            lines.append(f"  {index}. " + step.describe(merged))
        lines.append(
            "A dry run sends nothing. A real run sends each write and call once, "
            "releases the gate in a finally block, and never retries."
        )
        return lines


def substitute(text: str, values: dict[str, str]) -> str:
    """Replace every ``${name}`` with its input; an unknown name is refused."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise SequenceError(f"This sequence uses the input {name!r}, which has no value.")
        return str(values[name])

    return _INPUT_PATTERN.sub(replace, text)


def _text(value: Any) -> str:
    """A scalar as the text a node or argument parser expects."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _step(data: Any, *, where: str) -> Step:
    if not isinstance(data, dict):
        raise SequenceError(f"{where} is not an object.")
    kind = str(data.get("kind") or "").strip()
    if kind not in STEP_KINDS:
        raise SequenceError(
            f"{where} has kind {kind or '(none)'!r}; this build runs only "
            + ", ".join(STEP_KINDS)
            + "."
        )
    identifier = str(data.get("id") or "").strip()
    if not identifier:
        raise SequenceError(f"{where} of kind {kind!r} needs an 'id'.")
    if "path" in data:
        raise SequenceError(
            f"{where} ({identifier}) is addressed by a browse 'path'; this build addresses a step "
            "by 'node_id' only."
        )
    label = f"{where} ({identifier})"
    if kind == "delay":
        seconds = data.get("seconds")
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 0:
            raise SequenceError(f"{label} needs a positive 'seconds'.")
        return Step(id=identifier, kind=kind, seconds=float(seconds))
    if kind == "call":
        node_id = str(data.get("node_id") or "").strip()
        method_id = str(data.get("method_node_id") or "").strip()
        method_name = str(data.get("method_name") or "").strip()
        if not node_id:
            raise SequenceError(f"{label} needs the 'node_id' of the object that owns the method.")
        if not method_id and not method_name:
            raise SequenceError(
                f"{label} needs 'method_node_id' or 'method_name' so the method is named explicitly."
            )
        if method_id and method_name:
            raise SequenceError(
                f"{label} names the method twice ('method_node_id' and 'method_name'); keep one."
            )
        if method_name:
            raise SequenceError(
                f"{label} resolves the method by 'method_name'; this build calls a method by "
                "'method_node_id' only."
            )
        arguments = data.get("arguments") or []
        if not isinstance(arguments, list):
            raise SequenceError(f"{label} has 'arguments' that is not a list.")
        return Step(
            id=identifier,
            kind=kind,
            node_id=node_id,
            method_node_id=method_id,
            arguments=tuple(_text(item) for item in arguments),
        )
    node_id = str(data.get("node_id") or "").strip()
    if not node_id:
        raise SequenceError(f"{label} needs a 'node_id'.")
    if kind == "write":
        if "value" not in data:
            raise SequenceError(f"{label} needs a 'value' to write.")
        return Step(id=identifier, kind=kind, node_id=node_id, value=_text(data["value"]))
    expected = data.get("expected", data.get("value", None))
    if expected is None:
        raise SequenceError(f"{label} needs an 'expected' value.")
    tolerance = data.get("tolerance")
    if tolerance is not None and (
        not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool) or tolerance < 0
    ):
        raise SequenceError(f"{label} has a 'tolerance' that is not a non-negative number.")
    return Step(
        id=identifier,
        kind=kind,
        node_id=node_id,
        expected=_text(expected),
        tolerance=None if tolerance is None else float(tolerance),
        expect_failure=bool(data.get("optional", False)),
    )


def _precondition(data: Any, *, where: str) -> Precondition:
    if not isinstance(data, dict):
        raise SequenceError(f"{where} is not an object.")
    kind = str(data.get("kind") or "assert").strip()
    if kind != "assert":
        raise SequenceError(f"{where} has kind {kind!r}; this build supports 'assert' only.")
    identifier = str(data.get("id") or "").strip()
    node_id = str(data.get("node_id") or "").strip()
    if not identifier or not node_id:
        raise SequenceError(f"{where} needs an 'id' and a 'node_id'.")
    expected = data.get("expected", data.get("value", None))
    if expected is None:
        raise SequenceError(f"{where} ({identifier}) needs an 'expected' value.")
    return Precondition(
        id=identifier,
        node_id=node_id,
        expected=_text(expected),
        optional=bool(data.get("optional", False)),
    )


def _gate(data: Any) -> Gate:
    if data is None:
        return Gate()
    if not isinstance(data, dict):
        raise SequenceError("The sequence 'gate' is not an object.")
    for key in UNSUPPORTED_GATE_KEYS:
        if key in data and data[key] not in (None, False):
            raise SequenceError(
                f"The sequence gate sets {key!r}; this build has no {key} support, so it refuses the "
                "document instead of running without it."
            )
    on = data.get("on")
    off = data.get("off")
    if (on is None) != (off is None):
        raise SequenceError("A sequence gate needs both 'on' and 'off'; one of them is missing.")
    parts: dict[str, Step | None] = {"on": None, "off": None, "verify": None}
    for key in GATE_KINDS:
        raw = data.get(key)
        if raw is None:
            continue
        step = _step(raw, where=f"gate.{key}")
        if step.kind != "call" and key in ("on", "off"):
            raise SequenceError(
                f"gate.{key} is a {step.kind!r} step; a gate is taken and released by a method call."
            )
        parts[key] = step
    failure = str(data.get("on_failure") or "abort").strip()
    if failure != "abort":
        raise SequenceError(
            f"The sequence gate sets on_failure={failure!r}; this build aborts on the first failed "
            "step and never carries on."
        )
    return Gate(on=parts["on"], off=parts["off"], verify=parts["verify"])


def parse_sequence(document: dict[str, Any]) -> SequenceDocument:
    """Validate a parsed JSON object as a sequence document."""
    if not isinstance(document, dict):
        raise SequenceError("A sequence document must be a JSON object.")
    fmt = str(document.get("format") or "")
    if fmt != SEQUENCE_FORMAT:
        raise SequenceError(
            f"{fmt or 'this file'} is not an {SEQUENCE_FORMAT} document."
        )
    version = document.get("version", SEQUENCE_VERSION)
    try:
        version_number = int(version)
    except (TypeError, ValueError) as exc:
        raise SequenceError("The sequence's version is not a number.") from exc
    if version_number > SEQUENCE_VERSION:
        raise SequenceError(
            f"The sequence was written by a newer build (version {version_number}, this build reads "
            f"{SEQUENCE_VERSION})."
        )

    raw_inputs = document.get("inputs") or {}
    if not isinstance(raw_inputs, dict):
        raise SequenceError("The sequence 'inputs' must be an object.")
    inputs = {str(key): _text(value) for key, value in raw_inputs.items()}

    raw_preconditions = document.get("preconditions") or []
    if not isinstance(raw_preconditions, list):
        raise SequenceError("The sequence 'preconditions' must be a list.")
    preconditions = tuple(
        _precondition(item, where=f"precondition {index + 1}")
        for index, item in enumerate(raw_preconditions)
    )

    raw_steps = document.get("steps") or []
    if not isinstance(raw_steps, list) or not raw_steps:
        raise SequenceError("A sequence needs at least one step.")
    steps = tuple(
        _step(item, where=f"step {index + 1}") for index, item in enumerate(raw_steps)
    )

    identifiers = [step.id for step in steps]
    duplicates = sorted({name for name in identifiers if identifiers.count(name) > 1})
    if duplicates:
        raise SequenceError(f"Two steps share the id(s) {', '.join(duplicates)}.")

    return SequenceDocument(
        name=str(document.get("name") or "sequence"),
        description=str(document.get("description") or ""),
        inputs=inputs,
        preconditions=preconditions,
        gate=_gate(document.get("gate")),
        steps=steps,
    )


def load_sequence(path: Path | str) -> SequenceDocument:
    """Read and validate a sequence file; a newer or foreign file is refused by name."""
    target = Path(path)
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SequenceError(f"There is no sequence file at {target}.") from None
    except OSError as exc:
        raise SequenceError(f"The sequence file {target} could not be read: {exc}") from None
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SequenceError(f"{target} is not valid JSON: {exc.msg}.") from exc
    return parse_sequence(document)


__all__ = [
    "GATE_KINDS",
    "SEQUENCE_FORMAT",
    "SEQUENCE_VERSION",
    "STEP_KINDS",
    "Gate",
    "Precondition",
    "SequenceDocument",
    "Step",
    "load_sequence",
    "parse_sequence",
    "substitute",
]
