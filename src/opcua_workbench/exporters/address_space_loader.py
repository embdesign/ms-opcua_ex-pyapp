"""Read a versioned address-space document back into a snapshot.

A loader is not a reader: it restores exactly the facts the document contains and
never invents an endpoint, a timestamp or a value. An unknown newer version is
refused with an explanation.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ..errors import ExportError
from ..models import (
    AddressSpace,
    Edge,
    NamespaceEntry,
    NodeRecord,
    TraversalConfig,
    utc_now,
)
from .address_space import ADDRESS_SPACE_FORMAT, FORMAT_VERSION


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def figure_traversal(source: dict[str, Any]) -> TraversalConfig:
    traversal = source.get("traversal") or {}
    if not isinstance(traversal, dict):
        raise ExportError("The document's traversal block is malformed.")
    roots = source.get("start_node_ids") or []
    if not isinstance(roots, list) or not roots:
        raise ExportError("The document names no start node, so it cannot be compared.")
    try:
        return TraversalConfig(
            start_node_ids=[str(item) for item in roots],
            max_nodes=int(traversal.get("max_nodes", 20_000)),
            max_depth=int(traversal.get("max_depth", 0)),
            max_references_per_node=int(traversal.get("max_references_per_node", 2_000)),
            include_values=bool(traversal.get("include_values", False)),
            include_description=bool(traversal.get("include_description", False)),
        ).normalised()
    except (TypeError, ValueError) as exc:
        raise ExportError("The document's traversal block holds invalid numbers.") from exc


def address_space_from_document(payload: Any) -> AddressSpace:
    """Rebuild a snapshot from its JSON document."""
    if not isinstance(payload, dict):
        raise ExportError("An address-space document must contain a JSON object.")
    if payload.get("format") != ADDRESS_SPACE_FORMAT:
        raise ExportError(
            f"This is not an OPC UA Workbench address-space document (format {payload.get('format')!r})."
        )
    try:
        version = int(payload.get("format_version", FORMAT_VERSION))
    except (TypeError, ValueError) as exc:
        raise ExportError("The document's format_version is not a number.") from exc
    if version > FORMAT_VERSION:
        raise ExportError(
            f"The document was written by a newer build (format {version}, this build reads "
            f"{FORMAT_VERSION})."
        )

    source = payload.get("source") or {}
    if not isinstance(source, dict):
        raise ExportError("The document's source block is malformed.")
    summary = payload.get("summary") or {}
    if not isinstance(summary, dict):
        raise ExportError("The document's summary block is malformed.")

    space = AddressSpace(
        endpoint_url=_text(source.get("endpoint_url")),
        roots=[str(item) for item in source.get("start_node_ids") or []],
        config=figure_traversal(source),
        limits_hit=bool(summary.get("limits_hit", False)),
        cancelled=bool(summary.get("cancelled", False)),
        references_not_included=int(summary.get("references_not_included", 0) or 0),
        started=_parse_time(source.get("downloaded_at")) or utc_now(),
    )
    space.finished = _parse_time(source.get("downloaded_at"))

    for entry in payload.get("namespaces") or []:
        if isinstance(entry, dict) and entry.get("index") is not None:
            space.namespaces.append(NamespaceEntry(int(entry["index"]), _text(entry.get("uri"))))

    for item in payload.get("nodes") or []:
        if not isinstance(item, dict) or not item.get("node_id"):
            raise ExportError("A node entry has no node_id.")
        unavailable = item.get("unavailable") or {}
        if not isinstance(unavailable, dict):
            raise ExportError(f"Node {item.get('node_id')} has a malformed 'unavailable' block.")
        errors = item.get("errors") or []
        record = NodeRecord(
            node_id=_text(item.get("node_id")),
            browse_name=_text(item.get("browse_name")),
            display_name=_text(item.get("display_name")),
            node_class=_text(item.get("node_class")),
            data_type=_text(item.get("data_type")),
            value_rank=_text(item.get("value_rank")),
            value_text=_text(item.get("value")),
            description=_text(item.get("description")),
            namespace_uri=_text(item.get("namespace_uri")),
            depth=int(item.get("depth", 0) or 0),
            unavailable={str(key): _text(value) for key, value in unavailable.items()},
            errors=[str(note) for note in errors] if isinstance(errors, list) else [],
        )
        space.nodes[record.node_id] = record

    for item in payload.get("edges") or []:
        if not isinstance(item, dict) or not item.get("source") or not item.get("target"):
            continue
        space.edges.append(
            Edge(
                source=_text(item.get("source")),
                target=_text(item.get("target")),
                reference_type=_text(item.get("reference_type")),
                reference_type_name=_text(item.get("reference_type_name")),
            )
        )

    inaccessible = payload.get("inaccessible") or {}
    if isinstance(inaccessible, dict):
        space.inaccessible = {str(key): _text(value) for key, value in inaccessible.items()}
    document_errors = payload.get("errors") or []
    if isinstance(document_errors, list):
        space.errors = [str(note) for note in document_errors]
    return space


def load_address_space(path: Path | str) -> AddressSpace:
    """Read and validate one ``.json`` address-space document."""
    target = Path(path)
    if target.suffix.lower() != ".json":
        raise ExportError("An address-space document is a .json file.")
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ExportError(f"{target} could not be read: {exc}") from exc
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise ExportError(f"{target} is not valid JSON: {exc}") from exc
    return address_space_from_document(payload)
