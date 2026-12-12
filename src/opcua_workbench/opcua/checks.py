"""The read-only functional checks of one session.

Each check reads one server fact and reports it. A check never writes, never
retries and never turns "we do not know" into a pass: a refused read is *failed*
with its StatusCode, and a missing prerequisite (no connection, no session, no
known variable) is *skipped*.
"""

from __future__ import annotations

import time
from typing import Any

from ..models import FAILED, PASSED, SKIPPED, CheckResult, CheckRun, ConnectionInfo
from . import node_reader

#: The standard nodes the checks read (verified in docs/api-verification.md).
OBJECTS_FOLDER = "i=85"
SERVER_STATUS_STATE = "i=2259"
NAMESPACE_ARRAY = "i=2255"

DEMO_NAMESPACE_URI = "urn:opcua-workbench:demo"


def _timed(check_id: str, title: str, status: str, detail: str, started: float) -> CheckResult:
    return CheckResult(
        check_id=check_id,
        title=title,
        status=status,
        detail=detail,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def _check_connection(connection: ConnectionInfo | None) -> CheckResult:
    started = time.monotonic()
    if connection is None:
        return _timed("env.connection", "Session is connected", SKIPPED, "No session is connected.", started)
    detail = f"Connected to {connection.endpoint_url} with {connection.security_policy_label}"
    return _timed("env.connection", "Session is connected", PASSED, detail, started)


async def _read_value_check(session: Any, node_id: str, check_id: str, title: str) -> CheckResult:
    started = time.monotonic()
    try:
        payloads = await node_reader.read_value_payloads(session, [node_id])
    except Exception as exc:
        return _timed(check_id, title, FAILED, str(exc), started)
    payload, status = payloads.get(node_id, (None, "not read"))
    if status != "Good":
        return _timed(check_id, title, FAILED, f"{node_id} was refused: {status}.", started)
    return _timed(check_id, title, PASSED, f"{node_id} = {node_reader.format_value(payload)}", started)


async def run_checks(
    session: Any,
    connection: ConnectionInfo | None,
    namespaces: list[Any],
) -> CheckRun:
    """Run every read-only check once; ``session`` is ``None`` when disconnected."""
    results: list[CheckResult] = [_check_connection(connection)]
    endpoint_url = connection.endpoint_url if connection is not None else ""

    for check_id, title, node_id in (
        ("env.server_status", "ServerStatus.State is readable", SERVER_STATUS_STATE),
        ("env.namespace_array", "NamespaceArray is readable", NAMESPACE_ARRAY),
    ):
        started = time.monotonic()
        if session is None:
            results.append(_timed(check_id, title, SKIPPED, "No session is connected.", started))
            continue
        results.append(await _read_value_check(session, node_id, check_id, title))

    started = time.monotonic()
    if session is None:
        results.append(
            _timed(
                "protocol.browse_objects",
                "Objects folder is browsable",
                SKIPPED,
                "No session is connected.",
                started,
            )
        )
    else:
        try:
            children = await node_reader.browse_children(session, OBJECTS_FOLDER)
            status = PASSED if children else FAILED
            detail = f"{len(children)} child node(s) below {OBJECTS_FOLDER}."
            results.append(
                _timed("protocol.browse_objects", "Objects folder is browsable", status, detail, started)
            )
        except Exception as exc:
            results.append(
                _timed("protocol.browse_objects", "Objects folder is browsable", FAILED, str(exc), started)
            )

    started = time.monotonic()
    if session is None:
        results.append(
            _timed(
                "protocol.read_browse_name",
                "BrowseName of Objects is readable",
                SKIPPED,
                "No session is connected.",
                started,
            )
        )
    else:
        try:
            names = await node_reader.read_browse_names(session, [OBJECTS_FOLDER])
            name = names.get(OBJECTS_FOLDER)
            results.append(
                _timed(
                    "protocol.read_browse_name",
                    "BrowseName of Objects is readable",
                    PASSED if name else FAILED,
                    name or f"The BrowseName of {OBJECTS_FOLDER} was not returned.",
                    started,
                )
            )
        except Exception as exc:
            results.append(
                _timed(
                    "protocol.read_browse_name",
                    "BrowseName of Objects is readable",
                    FAILED,
                    str(exc),
                    started,
                )
            )

    results.append(await _check_demo_value(session, namespaces))
    return CheckRun(endpoint_url=endpoint_url, results=tuple(results))


async def _check_demo_value(session: Any, namespaces: list[Any]) -> CheckResult:
    """A value read from the demo model when the demo namespace is present."""
    started = time.monotonic()
    title = "A variable value is readable"
    if session is None:
        return _timed("protocol.read_value", title, SKIPPED, "No session is connected.", started)
    demo_index = next((entry.index for entry in namespaces if DEMO_NAMESPACE_URI in entry.uri), None)
    if demo_index is None:
        return _timed(
            "protocol.read_value",
            title,
            SKIPPED,
            f"The connected server has no {DEMO_NAMESPACE_URI} namespace; no known variable to read.",
            started,
        )
    return await _read_value_check(session, f"ns={demo_index};s=Temperature", "protocol.read_value", title)


__all__ = ["run_checks"]
