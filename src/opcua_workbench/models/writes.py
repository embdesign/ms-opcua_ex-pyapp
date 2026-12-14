"""Write models: a preview, an authority and one send's outcome.

These are plain data. A preview is what the operator sees *before* anything is
sent (the typed value, the node's type, the value the node holds now), an authority
names who asked for the send, and the result reports what the server answered plus
the read-back that follows it.

A read-back is **evidence, not proof**: the value could change again immediately,
and a cancelled send is ``outcome_unknown`` rather than failed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

WRITTEN = "written"
REFUSED = "refused"
OUTCOME_UNKNOWN = "outcome_unknown"
NOT_SENT = "not_sent"

#: Every outcome a write can report, in display text.
OUTCOME_TEXT: dict[str, str] = {
    WRITTEN: "written and read back",
    REFUSED: "refused by the server",
    OUTCOME_UNKNOWN: "outcome unknown (sent, no answer)",
    NOT_SENT: "not sent",
}


class WriteOutcome(StrEnum):
    """What happened to one write request."""

    WRITTEN = WRITTEN
    REFUSED = REFUSED
    OUTCOME_UNKNOWN = OUTCOME_UNKNOWN
    NOT_SENT = NOT_SENT

    @property
    def text(self) -> str:
        return OUTCOME_TEXT[self.value]


@dataclass(frozen=True, slots=True)
class WriteAuthority:
    """Who asked for a send. Every sending function requires one, with no default.

    ``source`` is the operator surface or document (for example
    ``"operator-dialog"``, ``"sequence:demo.json"`` or ``"cli:--confirm"``), and it
    may never be empty: a write that cannot name its authority is refused.
    """

    source: str
    detail: str = ""

    def __post_init__(self) -> None:
        if not self.source.strip():
            raise ValueError("A write needs the authority that asked for it.")

    def describe(self) -> str:
        return f"{self.source}" + (f" ({self.detail})" if self.detail else "")


@dataclass(frozen=True, slots=True)
class WritePreview:
    """A typed candidate value, ready to send or visibly refused.

    ``problem`` is set when the text could not be typed for this node; in that case
    nothing may be sent and :func:`write_service.send_prepared_write` raises instead.
    """

    node_id: str
    data_type_name: str
    data_type_id: int | None
    value_rank: int | None
    typed_name: str
    new_text: str
    current_text: str = ""
    is_array: bool = False
    problem: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def can_send(self) -> bool:
        return not self.problem

    def describe(self) -> str:
        head = f"{self.node_id} ← {self.new_text}"
        if self.problem:
            return f"{head}: {self.problem}"
        detail = f"{head} as {self.typed_name}"
        if self.value_rank is not None:
            detail += f" (rank {self.value_rank})"
        if self.current_text:
            detail += f", currently {self.current_text}"
        return detail


@dataclass(frozen=True, slots=True)
class WriteResult:
    """What one send did, with the read-back that followed it."""

    node_id: str
    outcome: WriteOutcome
    status: str
    sent_text: str = ""
    read_back_text: str | None = None
    matches: bool | None = None
    authority: str = ""
    notes: tuple[str, ...] = ()

    @property
    def wrote(self) -> bool:
        return self.outcome is WriteOutcome.WRITTEN

    def describe(self) -> str:
        parts = [f"{self.node_id}: {self.outcome.text} ({self.status})"]
        if self.sent_text:
            parts.append(f"sent {self.sent_text}")
        if self.read_back_text is not None:
            parts.append(f"read back {self.read_back_text}")
        if self.matches is False:
            parts.append("the read-back differs from what was sent")
        parts.extend(self.notes)
        return "; ".join(parts) + "."


__all__ = [
    "NOT_SENT",
    "OUTCOME_TEXT",
    "OUTCOME_UNKNOWN",
    "REFUSED",
    "WRITTEN",
    "WriteAuthority",
    "WriteOutcome",
    "WritePreview",
    "WriteResult",
]
