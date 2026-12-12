"""Versioned server-status snapshot document (JSON).

A snapshot is one read at one time; the document records when, from which
endpoint, and which facts the server did not state.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..errors import ExportError
from ..models import ServerStatusSnapshot, isoformat

STATUS_FORMAT = "opcua-workbench-server-status"
FORMAT_VERSION = 1


def status_document(snapshot: ServerStatusSnapshot) -> dict[str, Any]:
    return {
        "format": STATUS_FORMAT,
        "format_version": FORMAT_VERSION,
        "note": "One observation. 'unavailable' names every fact the server did not state.",
        "source": {
            "endpoint_url": snapshot.endpoint_url,
            "read_at": isoformat(snapshot.read_at),
        },
        "status": snapshot.to_export_dict(),
    }


def write_server_status(path: Path | str, snapshot: ServerStatusSnapshot) -> str:
    target = Path(path)
    if target.suffix.lower() != ".json":
        raise ExportError("A server-status snapshot is a .json file.")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(
        json.dumps(status_document(snapshot), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return str(target)
