"""Read ServerStatus, BuildInfo and OperationLimits.

Only standard nodes are read, each exactly once. The node ids below were verified
against the installed asyncua's standard nodeset and the demo server (see
``docs/api-verification.md``): ``ServiceLevel`` is ``i=2267`` (Byte 255 on the
demo) and ``Auditing`` is ``i=2994`` (the demo answers Good with a Null value).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from asyncua import ua

from ..models import BuildInfo, OperationLimit, ServerStatusSnapshot
from . import node_reader

#: Standard ServerStatus / Server object nodes (Part 5).
_STATUS_NODES: dict[str, int] = {
    "state": 2259,
    "current_time": 2258,
    "start_time": 2257,
    "product_uri": 2262,
    "manufacturer_name": 2263,
    "software_version": 2264,
    "build_number": 2265,
    "build_date": 2266,
    "service_level": 2267,
    "auditing": 2994,
    "seconds_till_shutdown": 2992,
    "shutdown_reason": 2993,
    "namespace_array": 2255,
    "server_array": 2254,
}

#: ServerCapabilities/OperationLimits children.
_OPERATION_LIMITS: tuple[tuple[str, int], ...] = (
    ("MaxNodesPerRead", 11705),
    ("MaxNodesPerWrite", 11707),
    ("MaxNodesPerMethodCall", 11709),
    ("MaxNodesPerBrowse", 11710),
    ("MaxNodesPerTranslateBrowsePathsToNodeIds", 11712),
    ("MaxNodesPerNodeManagement", 11713),
    ("MaxMonitoredItemsPerCall", 11714),
)

NOT_STATED = "not stated by the server"


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    number = _as_int(value)
    return None if number is None else bool(number)


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _as_text(value: Any) -> str:
    if isinstance(value, ua.LocalizedText):
        return str(value.Text or "")
    return "" if value is None else str(value)


async def read_server_status(session: Any, *, endpoint_url: str = "") -> ServerStatusSnapshot:
    """Read the standard status nodes once and build a snapshot."""
    node_ids = [f"i={node_id}" for node_id in _STATUS_NODES.values()]
    node_ids.extend(f"i={node_id}" for _name, node_id in _OPERATION_LIMITS)
    payloads = await node_reader.read_value_payloads(session, node_ids)
    snapshot = ServerStatusSnapshot(endpoint_url=endpoint_url)

    def take(name: str) -> tuple[Any, str]:
        """Return the payload and its status; record why a fact is missing."""
        payload, status = payloads.get(f"i={_STATUS_NODES[name]}", (None, "BadNoResult"))
        if status != "Good":
            snapshot.unavailable[name] = status
            return None, status
        if payload is None:
            snapshot.unavailable[name] = NOT_STATED
            return None, status
        return payload, status

    state_payload, state_status = take("state")
    snapshot.state_status = state_status
    if state_payload is not None:
        number = _as_int(state_payload)
        if number is None:
            snapshot.unavailable["state"] = "unreadable value"
        else:
            try:
                snapshot.state = ua.ServerState(number).name
            except ValueError:
                snapshot.state = f"Unknown ({number})"

    snapshot.current_time = _as_datetime(take("current_time")[0])
    snapshot.start_time = _as_datetime(take("start_time")[0])
    snapshot.service_level = _as_int(take("service_level")[0])
    snapshot.auditing = _as_bool(take("auditing")[0])
    snapshot.seconds_till_shutdown = _as_int(take("seconds_till_shutdown")[0])
    snapshot.shutdown_reason = _as_text(take("shutdown_reason")[0])

    snapshot.build_info = BuildInfo(
        product_uri=_as_text(take("product_uri")[0]),
        manufacturer_name=_as_text(take("manufacturer_name")[0]),
        software_version=_as_text(take("software_version")[0]),
        build_number=_as_text(take("build_number")[0]),
        build_date=_as_datetime(take("build_date")[0]),
    )

    namespaces, _status = take("namespace_array")
    snapshot.namespace_count = len(namespaces) if isinstance(namespaces, (list, tuple)) else 0
    servers, _status = take("server_array")
    snapshot.server_array_count = len(servers) if isinstance(servers, (list, tuple)) else 0

    for name, node_id in _OPERATION_LIMITS:
        payload, status = payloads.get(f"i={node_id}", (None, "BadNoResult"))
        if status != "Good":
            snapshot.operation_limits.append(OperationLimit(name, None, status))
        elif payload is None:
            snapshot.operation_limits.append(OperationLimit(name, None, NOT_STATED))
        else:
            value = _as_int(payload)
            snapshot.operation_limits.append(
                OperationLimit(name, value, "Good" if value is not None else "unreadable value")
            )
    return snapshot


__all__ = ["NOT_STATED", "read_server_status"]
