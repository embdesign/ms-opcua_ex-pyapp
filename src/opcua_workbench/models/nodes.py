"""Node-management models: a preview, an authority and one send's outcome.

Adding and deleting a node are guarded operations like a write or a method call:
the preview says exactly what would change and what else it would affect, and the
result reports the server's StatusCode plus the read-back evidence that followed.

An acknowledgement is evidence, not proof: a timeout is ``outcome_unknown`` because
the server may have applied the change before the answer was lost.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from .writes import NOT_SENT, OUTCOME_UNKNOWN, REFUSED

CREATED = "created"
DELETED = "deleted"

NODE_OUTCOME_TEXT: dict[str, str] = {
    CREATED: "added and read back",
    DELETED: "deleted",
    REFUSED: "refused by the server",
    OUTCOME_UNKNOWN: "outcome unknown (sent, no answer)",
    NOT_SENT: "not sent",
}

#: Node classes this build can add (no Method, ReferenceType or View).
SUPPORTED_NODE_CLASSES: tuple[str, ...] = ("Object", "Variable")

#: Built-in DataTypes this build can type an initial Variable value for.
NODE_DATA_TYPE_NAMES: tuple[str, ...] = (
    "Boolean",
    "SByte",
    "Byte",
    "Int16",
    "UInt16",
    "Int32",
    "UInt32",
    "Int64",
    "UInt64",
    "Float",
    "Double",
    "String",
    "DateTime",
    "Guid",
    "ByteString",
)


class NodeOutcome(StrEnum):
    """What happened to one add or delete request."""

    CREATED = CREATED
    DELETED = DELETED
    REFUSED = REFUSED
    OUTCOME_UNKNOWN = OUTCOME_UNKNOWN
    NOT_SENT = NOT_SENT

    @property
    def text(self) -> str:
        return NODE_OUTCOME_TEXT[self.value]


@dataclass(frozen=True, slots=True)
class NodeAddPreview:
    """A candidate new node, ready to send or visibly refused.

    ``problem`` is set when the request cannot be sent (invalid input, unreadable
    parent, duplicate browse name or an untyped value); nothing is sent in that case.
    """

    parent_id: str
    browse_name: str
    node_class: str
    browse_namespace: int = 0
    requested_id: str = ""
    data_type_name: str = ""
    data_type_id: int | None = None
    value_text: str = ""
    reference_type: str = ""
    type_definition: str = ""
    parent_browse_name: str = ""
    problem: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def can_send(self) -> bool:
        return not self.problem

    def qualified_browse_name(self) -> str:
        return f"{self.browse_namespace}:{self.browse_name}" if self.browse_namespace else self.browse_name

    def describe(self) -> str:
        target = self.requested_id or "server-assigned NodeId"
        head = (
            f"Add {self.node_class} {self.qualified_browse_name()!r} under "
            f"{self.parent_id or '?'} as {target}"
        )
        if self.problem:
            return f"{head}: {self.problem}"
        detail = head
        if self.reference_type:
            detail += f" via {self.reference_type}"
        if self.type_definition:
            detail += f", type {self.type_definition}"
        if self.node_class == "Variable" and self.data_type_name:
            detail += f", {self.data_type_name} = {self.value_text!r} (scalar, read/write)"
        return detail


@dataclass(frozen=True, slots=True)
class NodeAddResult:
    """What one add request did, with any read-back that followed it."""

    parent_id: str
    browse_name: str
    requested_id: str
    outcome: NodeOutcome
    status: str
    added_id: str = ""
    read_back: str = ""
    authority: str = ""
    notes: tuple[str, ...] = ()

    @property
    def added(self) -> bool:
        return self.outcome is NodeOutcome.CREATED

    def describe(self) -> str:
        parts = [f"Add {self.browse_name!r} under {self.parent_id}: {self.outcome.text} ({self.status})"]
        if self.added_id:
            parts.append(f"server returned {self.added_id}")
        if self.read_back:
            parts.append(f"read back {self.read_back}")
        parts.extend(self.notes)
        return "; ".join(parts) + "."


@dataclass(frozen=True, slots=True)
class NodeDeletePreview:
    """The node a delete would remove, and what else the delete touches."""

    node_id: str
    browse_name: str = ""
    display_name: str = ""
    node_class: str = ""
    child_count: int = 0
    problem: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def can_send(self) -> bool:
        return not self.problem

    def describe(self) -> str:
        label = self.browse_name or self.node_id
        head = f"Delete {label} ({self.node_class or 'unknown class'}) at {self.node_id}"
        if self.problem:
            return f"{head}: {self.problem}"
        if self.child_count:
            return f"{head}; it has {self.child_count} child node(s), which are not deleted"
        return f"{head}; it has no child nodes"


@dataclass(frozen=True, slots=True)
class NodeDeleteResult:
    """What one delete request did, with its read-back evidence."""

    node_id: str
    outcome: NodeOutcome
    status: str
    authority: str = ""
    read_back: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def deleted(self) -> bool:
        return self.outcome is NodeOutcome.DELETED

    def describe(self) -> str:
        parts = [f"Delete {self.node_id}: {self.outcome.text} ({self.status})"]
        if self.read_back:
            parts.append(self.read_back)
        parts.extend(self.notes)
        return "; ".join(parts) + "."


__all__ = [
    "CREATED",
    "DELETED",
    "NODE_DATA_TYPE_NAMES",
    "NODE_OUTCOME_TEXT",
    "NodeAddPreview",
    "NodeAddResult",
    "NodeDeletePreview",
    "NodeDeleteResult",
    "NodeOutcome",
    "SUPPORTED_NODE_CLASSES",
]
