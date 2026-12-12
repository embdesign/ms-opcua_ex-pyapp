"""Versioned address-space export.

The document is a *bounded observation*: the summary states the budget, whether
it was cut short, and which nodes could not be read. Nothing here imports Qt or
asyncua, so an export can be tested and re-read without a server.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from ..errors import ExportError
from ..models import AddressSpace, isoformat

ADDRESS_SPACE_FORMAT = "opcua-workbench-address-space"
FORMAT_VERSION = 1

CSV_COLUMNS = (
    "node_id",
    "browse_name",
    "display_name",
    "node_class",
    "data_type",
    "value_rank",
    "value",
    "description",
    "namespace_uri",
    "depth",
    "unavailable_attributes",
    "errors",
)


def document(space: AddressSpace) -> dict[str, Any]:
    """The versioned JSON document for one snapshot."""
    config = space.config
    return {
        "format": ADDRESS_SPACE_FORMAT,
        "format_version": FORMAT_VERSION,
        "note": "A bounded observation; read summary.complete before treating it as an inventory.",
        "source": {
            "endpoint_url": space.endpoint_url,
            "start_node_ids": list(space.roots),
            "downloaded_at": isoformat(space.finished or space.started),
            "traversal": {
                "max_nodes": config.max_nodes,
                "max_depth": config.max_depth,
                "max_references_per_node": config.max_references_per_node,
                "include_values": config.include_values,
                "include_description": config.include_description,
            },
        },
        "namespaces": [{"index": entry.index, "uri": entry.uri} for entry in space.namespaces],
        "summary": {
            "nodes": space.node_count,
            "references": space.edge_count,
            "values_included": config.include_values,
            "descriptions_included": config.include_description,
            "complete": space.complete,
            "limits_hit": space.limits_hit,
            "cancelled": space.cancelled,
            "nodes_inaccessible": len(space.inaccessible),
            "references_not_included": space.references_not_included,
            "errors": len(space.errors),
        },
        "nodes": [_node_document(space, node_id) for node_id in space.nodes],
        "inaccessible": dict(space.inaccessible),
        "errors": list(space.errors),
        "edges": [
            {
                "source": edge.source,
                "target": edge.target,
                "reference_type": edge.reference_type,
                "reference_type_name": edge.reference_type_name,
            }
            for edge in space.edges
        ],
    }


def _node_document(space: AddressSpace, node_id: str) -> dict[str, Any]:
    record = space.nodes[node_id]
    payload: dict[str, Any] = {
        "node_id": record.node_id,
        "browse_name": record.browse_name,
        "display_name": record.display_name,
        "node_class": record.node_class,
        "data_type": record.data_type,
        "value_rank": record.value_rank,
        "namespace_uri": record.namespace_uri,
        "depth": record.depth,
        "unavailable": dict(record.unavailable),
        "errors": list(record.errors),
    }
    if space.config.include_values:
        payload["value"] = record.value_text
    if space.config.include_description:
        payload["description"] = record.description
    return payload


def json_text(space: AddressSpace) -> str:
    return json.dumps(document(space), indent=2, ensure_ascii=False) + "\n"


def csv_text(space: AddressSpace) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for node_id in space.nodes:
        record = space.nodes[node_id]
        writer.writerow(
            {
                "node_id": record.node_id,
                "browse_name": record.browse_name,
                "display_name": record.display_name,
                "node_class": record.node_class,
                "data_type": record.data_type,
                "value_rank": record.value_rank,
                "value": record.value_text,
                "description": record.description,
                "namespace_uri": record.namespace_uri,
                "depth": record.depth,
                "unavailable_attributes": "; ".join(
                    f"{name}={status}" for name, status in sorted(record.unavailable.items())
                ),
                "errors": "; ".join(record.errors),
            }
        )
    return buffer.getvalue()


def _write_atomic(path: Path, text: str, encoding: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding=encoding)
    temporary.replace(path)


def write_address_space(path: Path | str, space: AddressSpace) -> str:
    """Write ``.json`` or ``.csv`` according to the suffix; returns the path text."""
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix == ".json":
        _write_atomic(target, json_text(space), "utf-8")
    elif suffix == ".csv":
        # utf-8-sig so a spreadsheet reads non-ASCII names correctly.
        _write_atomic(target, csv_text(space), "utf-8-sig")
    else:
        raise ExportError("An address-space export must be a .json or .csv file.")
    return str(target)
