"""Versioned check-run reports in JSON and HTML.

Both writers serialise the run they are given and nothing else: they never read a
server, never re-run a check and never soften a status. The HTML writer escapes
every value it writes, so a server string can never inject markup.
"""

from __future__ import annotations

import html
import json
from typing import Any

from .models import CheckRun

REPORT_FORMAT = "opcua-workbench-check-report"
REPORT_VERSION = 1


def report_document(run: CheckRun) -> dict[str, Any]:
    """The JSON-safe document of one check run."""
    return {
        "format": REPORT_FORMAT,
        "version": REPORT_VERSION,
        "endpoint_url": run.endpoint_url,
        "started_at": run.started_at.isoformat(),
        "summary": {
            "passed": run.passed(),
            "failed": run.failed(),
            "skipped": run.skipped(),
            "ok": run.ok(),
        },
        "checks": [
            {
                "id": result.check_id,
                "title": result.title,
                "status": result.status,
                "detail": result.detail,
                "duration_ms": result.duration_ms,
            }
            for result in run.results
        ],
    }


def report_json(run: CheckRun, *, indent: int = 2) -> str:
    """The JSON report text (UTF-8, trailing newline)."""
    return json.dumps(report_document(run), indent=indent, ensure_ascii=False) + "\n"


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def report_html(run: CheckRun) -> str:
    """The HTML report text; every cell is escaped and every status is verbatim."""
    rows = "\n".join(
        f"<tr class=\"{_esc(result.status)}\"><td>{_esc(result.check_id)}</td>"
        f"<td>{_esc(result.title)}</td><td>{_esc(result.status)}</td>"
        f"<td>{_esc(result.detail)}</td><td>{result.duration_ms}</td></tr>"
        for result in run.results
    )
    return (
        "<!DOCTYPE html>\n"
        "<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<title>OPC UA Workbench check report</title>"
        "<style>body{font-family:sans-serif;margin:2rem}"
        "table{border-collapse:collapse}th,td{border:1px solid #888;padding:.3rem .6rem;"
        "text-align:left}.failed{background:#fdd}.skipped{color:#666}</style></head><body>"
        f"<h1>Check report</h1><p>{_esc(run.endpoint_url or 'no endpoint')} — "
        f"{_esc(run.started_at.isoformat())}</p>"
        f"<p>{_esc(run.summary())}</p>"
        "<table><thead><tr><th>Check</th><th>Title</th><th>Status</th><th>Detail</th>"
        f"<th>ms</th></tr></thead><tbody>\n{rows}\n</tbody></table>"
        f"<p class=\"skipped\">{_esc(REPORT_FORMAT)} {REPORT_VERSION}</p>"
        "</body></html>\n"
    )


__all__ = ["REPORT_FORMAT", "REPORT_VERSION", "report_document", "report_html", "report_json"]
