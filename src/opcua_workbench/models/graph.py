"""Address-space facts: browse options, child entries and node details."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..defaults import DEFAULT_MAX_REFERENCES_PER_NODE, DEFAULT_REFERENCE_TYPE_ID
from ..errors import InvalidNodeIdError

_NODE_ID_RE = re.compile(r"^(?:ns=\d+;)?(?:i=\d+|s=[^;]*|g=[0-9a-fA-F-]+|b=[A-Za-z0-9+/=]+)$")

_HINT = "Expected forms like 'i=85', 'ns=2;i=42' or 'ns=2;s=Temperature'."


def clean_node_id(value: Any) -> str:
    """Validate user-facing NodeId text without importing asyncua.

    The protocol layer still converts with ``ua.NodeId.from_string``; this check
    only gives the GUI an early, explained refusal for obviously wrong input.
    Expanded NodeIds (``nsu=``) are refused here because a namespace *index* is
    what the rest of the client addresses.
    """
    text = str(value or "").strip()
    if not text:
        raise InvalidNodeIdError(f"NodeId must not be empty. {_HINT}")
    if not _NODE_ID_RE.match(text):
        raise InvalidNodeIdError(f"{text!r} is not a NodeId. {_HINT}")
    return text


@dataclass(slots=True)
class BrowseOptions:
    """The browse filter a tree expansion sends.

    ``describe()`` is the text a status line shows, so a collapsed option can
    never shape a request silently.
    """

    reference_type_id: str = DEFAULT_REFERENCE_TYPE_ID
    include_subtypes: bool = True
    direction: str = "Forward"
    node_class_mask: int = 0
    max_references_per_node: int = DEFAULT_MAX_REFERENCES_PER_NODE

    def describe(self) -> str:
        parts = [f"references {self.reference_type_id}", self.direction]
        if self.include_subtypes:
            parts.append("including subtypes")
        if self.node_class_mask:
            parts.append(f"node class mask {self.node_class_mask}")
        parts.append(f"up to {self.max_references_per_node} references per node")
        return ", ".join(parts)


@dataclass(slots=True)
class ChildEntry:
    """One child row of a browse result."""

    node_id: str
    browse_name: str
    display_name: str
    node_class: str
    reference_type: str = ""
    has_children: bool = False
    status: str = "Good"

    def label(self) -> str:
        name = self.display_name or self.browse_name or self.node_id
        return f"{name} ({self.node_class})" if self.node_class else name


@dataclass(slots=True)
class NodeAttribute:
    """One attribute row of the inspector, with its own status."""

    name: str
    value: str
    status: str = "Good"

    @property
    def available(self) -> bool:
        return self.status in ("", "Good")


@dataclass(slots=True)
class NodeDetails:
    """Everything the inspector shows for one node."""

    node_id: str
    browse_name: str = ""
    display_name: str = ""
    node_class: str = ""
    data_type: str = ""
    value_rank: str = ""
    value_text: str = ""
    description: str = ""
    source_timestamp: datetime | None = None
    server_timestamp: datetime | None = None
    status: str = "Good"
    attributes: list[NodeAttribute] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def attribute_rows(self) -> list[NodeAttribute]:
        """Attributes that carry a fact, in a stable display order."""
        base = [
            NodeAttribute("BrowseName", self.browse_name),
            NodeAttribute("DisplayName", self.display_name),
            NodeAttribute("NodeClass", self.node_class),
        ]
        if self.data_type:
            base.append(NodeAttribute("DataType", self.data_type))
        if self.value_rank:
            base.append(NodeAttribute("ValueRank", self.value_rank))
        return base + list(self.attributes)
