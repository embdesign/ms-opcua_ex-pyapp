"""Condition state as one read observation.

A condition exposes its state as components; this module keeps exactly what the
server answered. ``None`` means *not exposed* or *unreadable*, never ``False``: a
state the node does not have is not a state that is off.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The standard condition-state components of Part 9 the reader asks for.
CONDITION_STATE_COMPONENTS = ("AckedState", "ConfirmedState", "EnabledState")

#: ``Retain`` is a property of ConditionType, not a state variable.
CONDITION_RETAIN_PROPERTY = "Retain"


def describe_condition_value(value: bool | None) -> str:
    """Text for one condition fact; an absent fact is named, not guessed."""
    if value is None:
        return "not exposed"
    return "true" if value else "false"


@dataclass(slots=True)
class ConditionState:
    """The state facts of one condition node as they were read once."""

    node_id: str
    browse_name: str = ""
    acked: bool | None = None
    confirmed: bool | None = None
    enabled: bool | None = None
    retain: bool | None = None
    problems: tuple[str, ...] = ()

    def label(self) -> str:
        return self.browse_name or self.node_id

    def facts(self) -> tuple[tuple[str, bool | None], ...]:
        return (
            ("AckedState", self.acked),
            ("ConfirmedState", self.confirmed),
            ("EnabledState", self.enabled),
            ("Retain", self.retain),
        )

    def exposes_any_state(self) -> bool:
        return any(value is not None for _name, value in self.facts())

    def line(self) -> str:
        facts = ", ".join(f"{name}: {describe_condition_value(value)}" for name, value in self.facts())
        return f"{self.label()} — {facts}"

    def problem_text(self) -> str:
        return "\n".join(self.problems)
