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
    ``current_text`` is the value the node held when the preview read it, as display
    text; ``restorable_text`` is the same value as text this build can type back, and
    is empty when it cannot be represented that way.
    """

    node_id: str
    data_type_name: str
    data_type_id: int | None
    value_rank: int | None
    typed_name: str
    new_text: str
    current_text: str = ""
    restorable_text: str = ""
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


#: Metadata attributes this build can write (Value is the separate value write).
METADATA_ATTRIBUTES: tuple[str, ...] = ("Description", "DisplayName", "BrowseName")


@dataclass(frozen=True, slots=True)
class RestorePreview:
    """One **explicit** restore: writing back a value this client read before a write.

    A restore is not a second write path: ``write`` is the same :class:`WritePreview`,
    typed from the node's own DataType and sent by the same single sender. It exists so
    "put the previous value back" is never automatic and never a second implementation.
    ``previous_source`` says when the value was read; a value that no longer types for
    the node comes back with a ``problem`` and cannot be sent.
    """

    node_id: str
    previous_text: str
    write: WritePreview
    previous_source: str = ""

    @property
    def can_send(self) -> bool:
        return self.write.can_send

    @property
    def problem(self) -> str:
        return self.write.problem

    def describe(self) -> str:
        origin = f" (read {self.previous_source})" if self.previous_source else ""
        head = f"Restore {self.node_id} to {self.previous_text!r}{origin}"
        if self.problem:
            return f"{head}: {self.problem}"
        detail = f"{head} as {self.write.typed_name}"
        if self.write.current_text:
            detail += f", currently {self.write.current_text}"
        return detail


@dataclass(frozen=True, slots=True)
class MetadataPreview:
    """A metadata attribute change, ready to send or visibly refused."""

    node_id: str
    attribute: str
    current_text: str
    new_text: str
    typed_name: str
    problem: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def can_send(self) -> bool:
        return not self.problem

    def describe(self) -> str:
        head = f"{self.node_id}.{self.attribute} ← {self.new_text!r}"
        if self.problem:
            return f"{head}: {self.problem}"
        detail = f"{head} as {self.typed_name}"
        if self.current_text:
            detail += f", currently {self.current_text!r}"
        return detail


@dataclass(frozen=True, slots=True)
class MetadataResult:
    """What one metadata write did, with the read-back that followed it."""

    node_id: str
    attribute: str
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
        parts = [
            f"{self.node_id}.{self.attribute}: {self.outcome.text} ({self.status})"
        ]
        if self.sent_text:
            parts.append(f"sent {self.sent_text!r}")
        if self.read_back_text is not None:
            parts.append(f"read back {self.read_back_text!r}")
        if self.matches is False:
            parts.append("the read-back differs from what was sent")
        parts.extend(self.notes)
        return "; ".join(parts) + "."


CALLED = "called"

#: Every outcome a method call can report, in display text.
CALL_OUTCOME_TEXT: dict[str, str] = {
    CALLED: "called",
    REFUSED: "refused by the server",
    OUTCOME_UNKNOWN: "outcome unknown (sent, no answer)",
    NOT_SENT: "not sent",
}


class CallOutcome(StrEnum):
    """What happened to one method call (a different verb from a value write)."""

    CALLED = CALLED
    REFUSED = REFUSED
    OUTCOME_UNKNOWN = OUTCOME_UNKNOWN
    NOT_SENT = NOT_SENT

    @property
    def text(self) -> str:
        return CALL_OUTCOME_TEXT[self.value]


@dataclass(frozen=True, slots=True)
class CallPreview:
    """A typed argument list for one method, ready to send or visibly refused."""

    object_id: str
    method_id: str
    argument_types: tuple[str, ...] = ()
    argument_names: tuple[str, ...] = ()
    argument_texts: tuple[str, ...] = ()
    problem: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def can_send(self) -> bool:
        return not self.problem

    def describe(self) -> str:
        if self.problem:
            return f"{self.object_id} → {self.method_id}: {self.problem}"
        if not self.argument_texts:
            return f"{self.object_id} → {self.method_id}: no arguments"
        pairs = ", ".join(
            f"{name or 'argument'} = {text} ({label})"
            for name, text, label in zip(
                self.argument_names or tuple("" for _ in self.argument_texts),
                self.argument_texts,
                self.argument_types,
                strict=False,
            )
        )
        return f"{self.object_id} → {self.method_id}: {pairs}"


@dataclass(frozen=True, slots=True)
class CallResult:
    """What one method call answered, including any output arguments.

    ``outputs`` is the display text of each output argument and may be truncated;
    ``output_payloads`` holds the server's own plain values for a caller that needs the
    bytes (a ``FileType`` read), never an ``asyncua`` object.
    """

    object_id: str
    method_id: str
    outcome: CallOutcome
    status: str
    outputs: tuple[str, ...] = ()
    output_payloads: tuple[object, ...] = ()
    authority: str = ""
    notes: tuple[str, ...] = ()

    @property
    def called(self) -> bool:
        return self.outcome is CallOutcome.CALLED

    def describe(self) -> str:
        parts = [f"{self.object_id} → {self.method_id}: {self.outcome.text} ({self.status})"]
        if self.outputs:
            parts.append("outputs " + ", ".join(self.outputs))
        parts.extend(self.notes)
        return "; ".join(parts) + "."


__all__ = [
    "CALLED",
    "CALL_OUTCOME_TEXT",
    "METADATA_ATTRIBUTES",
    "CallOutcome",
    "CallPreview",
    "CallResult",
    "MetadataPreview",
    "MetadataResult",
    "NOT_SENT",
    "OUTCOME_TEXT",
    "OUTCOME_UNKNOWN",
    "REFUSED",
    "WRITTEN",
    "RestorePreview",
    "WriteAuthority",
    "WriteOutcome",
    "WritePreview",
    "WriteResult",
]
