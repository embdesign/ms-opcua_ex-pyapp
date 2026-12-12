"""Address-space snapshots: download configuration, records and their evidence.

A snapshot is a *bounded observation*: it records the node limit, depth, whether it
was cancelled and which nodes could not be read, so an export can never be
mistaken for a complete inventory of the server.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from .. import defaults
from ..errors import ConfigurationError
from .common import NamespaceEntry, isoformat, utc_now
from .graph import NodeAttribute

_NODE_INDEX_RE = re.compile(r"^ns=(\d+);")


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(int(value), high))


@dataclass(slots=True)
class TraversalConfig:
    """The budget of one download."""

    start_node_ids: list[str] = field(default_factory=lambda: ["i=85"])
    max_nodes: int = defaults.DEFAULT_DOWNLOAD_MAX_NODES
    max_depth: int = defaults.DEFAULT_DOWNLOAD_MAX_DEPTH
    max_references_per_node: int = defaults.DEFAULT_MAX_REFERENCES_PER_NODE
    include_values: bool = False
    include_description: bool = False
    batch_size: int = defaults.DEFAULT_DOWNLOAD_BATCH_SIZE
    concurrency: int = defaults.DEFAULT_DOWNLOAD_CONCURRENCY

    def normalised(self) -> TraversalConfig:
        roots = [str(item).strip() for item in self.start_node_ids if str(item).strip()]
        if not roots:
            raise ConfigurationError("A download needs at least one start node.")
        return TraversalConfig(
            start_node_ids=roots,
            max_nodes=_clamp(self.max_nodes, 1, defaults.MAX_DOWNLOAD_MAX_NODES),
            max_depth=_clamp(self.max_depth, 0, defaults.MAX_DOWNLOAD_MAX_DEPTH),
            max_references_per_node=_clamp(
                self.max_references_per_node, 1, defaults.DEFAULT_MAX_REFERENCES_PER_NODE
            ),
            include_values=bool(self.include_values),
            include_description=bool(self.include_description),
            batch_size=_clamp(self.batch_size, 1, defaults.MAX_DOWNLOAD_BATCH_SIZE),
            concurrency=_clamp(self.concurrency, 1, defaults.MAX_DOWNLOAD_CONCURRENCY),
        )

    def describe(self) -> str:
        depth = "no depth limit" if self.max_depth == 0 else f"depth {self.max_depth}"
        return (
            f"up to {self.max_nodes} node(s), {depth}, "
            f"{'values included' if self.include_values else 'values not read'}, "
            f"{'descriptions included' if self.include_description else 'descriptions not read'}"
        )


@dataclass(slots=True)
class NodeRecord:
    """One observed node, with the status of every fact it claims."""

    node_id: str
    browse_name: str = ""
    display_name: str = ""
    node_class: str = ""
    data_type: str = ""
    value_rank: str = ""
    value_text: str = ""
    description: str = ""
    namespace_uri: str = ""
    depth: int = 0
    attributes: list[NodeAttribute] = field(default_factory=list)
    #: attribute name -> StatusCode text for attributes the server refused.
    unavailable: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def label(self) -> str:
        return self.display_name or self.browse_name or self.node_id


@dataclass(slots=True)
class Edge:
    """One reference between two nodes of the snapshot."""

    source: str
    target: str
    reference_type: str = ""
    reference_type_name: str = ""


@dataclass(slots=True)
class DownloadProgress:
    """Progress reported from the worker loop to the GUI."""

    phase: str
    nodes: int = 0
    edges: int = 0
    browsed: int = 0
    message: str = ""


@dataclass(slots=True)
class AddressSpace:
    """A bounded observation of a server's address space."""

    endpoint_url: str = ""
    roots: list[str] = field(default_factory=list)
    nodes: dict[str, NodeRecord] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    namespaces: list[NamespaceEntry] = field(default_factory=list)
    config: TraversalConfig = field(default_factory=TraversalConfig)
    limits_hit: bool = False
    cancelled: bool = False
    references_not_included: int = 0
    inaccessible: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    started: datetime = field(default_factory=utc_now)
    finished: datetime | None = None

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    @property
    def edge_count(self) -> int:
        return len(self.edges)

    @property
    def complete(self) -> bool:
        """True only when nothing was cut short and nothing was refused."""
        return not self.limits_hit and not self.cancelled and not self.inaccessible and not self.errors

    def namespace_uri_of(self, node_id: str) -> str:
        match = _NODE_INDEX_RE.match(node_id or "")
        if not match:
            return self.namespaces[0].uri if self.namespaces else ""
        index = int(match.group(1))
        for entry in self.namespaces:
            if entry.index == index:
                return entry.uri
        return ""

    def summary_text(self) -> str:
        parts = [f"{self.node_count} node(s), {self.edge_count} reference(s)"]
        if self.endpoint_url:
            parts.append(f"from {self.endpoint_url}")
        parts.append(
            "values included" if self.config.include_values else "values not read"
        )
        if self.cancelled:
            parts.append("cancelled; the snapshot is partial")
        if self.limits_hit:
            parts.append("node limit reached; the snapshot is partial")
        if self.inaccessible:
            parts.append(f"{len(self.inaccessible)} node(s) could not be read")
        if self.references_not_included:
            parts.append(f"{self.references_not_included} reference(s) point outside the snapshot")
        if self.errors:
            parts.append(f"{len(self.errors)} error(s)")
        return "; ".join(parts)

    def coverage_text(self) -> str:
        """One paragraph naming exactly what the snapshot does and does not contain."""
        parts = [self.summary_text() + ".", f"Downloaded with {self.config.describe()}."]
        if self.config.include_description:
            parts.append("Descriptions were read and are included.")
        if self.started:
            parts.append(f"Started {isoformat(self.started)}.")
        return " ".join(parts)
