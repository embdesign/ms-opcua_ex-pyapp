"""Versioned comparison document (JSON).

The document states the two sources, whether the comparison was like-for-like, and
every warning, so a difference list is never read as a verdict on its own.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..errors import ExportError
from ..models import ComparisonResult

COMPARISON_FORMAT = "opcua-workbench-comparison"
FORMAT_VERSION = 1


def comparison_document(result: ComparisonResult) -> dict[str, Any]:
    return {
        "format": COMPARISON_FORMAT,
        "format_version": FORMAT_VERSION,
        "note": "Read scope.like_for_like and warnings before treating a difference as a device change.",
        "sources": {
            "reference": {
                "endpoint_url": result.reference_endpoint,
                "start_node_ids": list(result.reference_roots),
                "nodes": result.reference_nodes,
            },
            "candidate": {
                "endpoint_url": result.candidate_endpoint,
                "start_node_ids": list(result.candidate_roots),
                "nodes": result.candidate_nodes,
            },
        },
        "scope": {
            "like_for_like": result.like_for_like,
        },
        "summary": {
            "missing_in_candidate": result.missing,
            "extra_in_candidate": result.extra,
            "changed": result.changed,
            "not_comparable": result.not_comparable,
            "truncated": result.truncated,
            "total_differences": result.total_differences,
        },
        "warnings": list(result.warnings),
        "differences": [
            {
                "kind": difference.kind,
                "node_key": difference.node_key,
                "attribute": difference.attribute,
                "reference_value": difference.reference_value,
                "candidate_value": difference.candidate_value,
                "detail": difference.detail,
            }
            for difference in result.differences
        ],
    }


def write_comparison(path: Path | str, result: ComparisonResult) -> str:
    target = Path(path)
    if target.suffix.lower() != ".json":
        raise ExportError("A comparison report is a .json file.")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(
        json.dumps(comparison_document(result), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return str(target)
