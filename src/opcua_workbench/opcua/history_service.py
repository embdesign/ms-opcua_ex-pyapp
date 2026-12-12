"""Raw history read: one bounded request per node, one observation.

The single ``HistoryRead`` implementation of the application. It reads raw
(modified) values for one node and reports exactly what the server answered: the
result StatusCode, the values with their own statuses and timestamps, and whether
the server still holds more values in the window. A window the server refused is
reported, never raised into a "failed" verdict; a continuation point is reported
and released instead of being paged silently.

Verified API (asyncua 2.1.0): ``Session.history_read(params)`` (reached as
``client.uaclient.session.history_read``) takes one ``HistoryReadParameters`` with
a typed ``HistoryReadDetails`` (``ReadRawModifiedDetails``) and one
``HistoryReadValueId`` per node, and returns one ``HistoryReadResult`` per node
whose ``HistoryData`` is a ``HistoryData`` with ``DataValues``.
"""

from __future__ import annotations

import asyncio
from typing import Any

from asyncua import ua

from ..errors import BrowseError
from ..models import HistoryQuery, HistoryResult, HistorySample
from . import node_reader
from .ua_names import status_name


def build_history_request(node_id: str, query: HistoryQuery) -> ua.HistoryReadParameters:
    """One raw history read request for one node."""
    settings = query.normalised()
    details = ua.ReadRawModifiedDetails()
    details.IsReadModified = False
    details.StartTime = settings.start or ua.get_win_epoch()
    details.EndTime = settings.end or ua.get_win_epoch()
    details.NumValuesPerNode = settings.num_values
    details.ReturnBounds = False

    value_id = ua.HistoryReadValueId()
    value_id.NodeId = node_reader.parse_node_id(node_id)
    value_id.IndexRange = ""
    value_id.ContinuationPoint = b""

    params = ua.HistoryReadParameters()
    params.HistoryReadDetails = details
    params.TimestampsToReturn = ua.TimestampsToReturn.Both
    params.ReleaseContinuationPoints = False
    params.NodesToRead.append(value_id)
    return params


def _build_release_request(node_id: str, continuation_point: bytes) -> ua.HistoryReadParameters:
    value_id = ua.HistoryReadValueId()
    value_id.NodeId = node_reader.parse_node_id(node_id)
    value_id.IndexRange = ""
    value_id.ContinuationPoint = continuation_point
    params = ua.HistoryReadParameters()
    params.TimestampsToReturn = ua.TimestampsToReturn.Both
    params.ReleaseContinuationPoints = True
    params.NodesToRead.append(value_id)
    return params


def _sample(value: ua.DataValue) -> HistorySample:
    return HistorySample(
        value_text=node_reader.format_value(value.Value.Value if value.Value is not None else None),
        status=status_name(value.StatusCode),
        source_timestamp=value.SourceTimestamp or None,
        server_timestamp=value.ServerTimestamp or None,
    )


async def read_history(session: Any, node_id: str, query: HistoryQuery) -> HistoryResult:
    """Read the raw history of one node once; nothing is cached or tracked."""
    normalised = node_reader.parse_node_id(node_id).to_string()
    params = build_history_request(normalised, query)
    try:
        results = await session.history_read(params)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        raise BrowseError(f"Reading the history of {normalised} failed: {exc}.") from exc
    if len(results) != 1:
        raise BrowseError(
            f"The server returned {len(results)} history result(s) for one requested node; "
            "the reply is incomplete."
        )
    result = results[0]
    status = status_name(result.StatusCode)
    if not result.StatusCode.is_good():
        return HistoryResult(node_id=normalised, status=status, problems=(f"The server refused the read: {status}.",))

    data = result.HistoryData
    values = list(getattr(data, "DataValues", None) or [])
    samples = tuple(_sample(value) for value in values)
    continuation = bool(result.ContinuationPoint)
    problems: list[str] = []
    if not samples and not continuation:
        # A Good result with no values is all the server said: it is not proof
        # that the node has no history, only that this window returned nothing.
        problems.append(
            "The server returned no values in this window; it does not say whether the node has history."
        )
    if samples and len(samples) >= query.normalised().num_values and not continuation:
        # A server may clip at NumValuesPerNode without returning a continuation
        # point, so reaching the bound is reported as unknown, not as complete.
        problems.append(
            f"The result reached the requested bound of {query.normalised().num_values} value(s); "
            "the server did not report whether more values exist."
        )
    if continuation:
        problems.append(
            "The server returned a continuation point: more values exist in this window and were not read."
        )
        try:
            await session.history_read(_build_release_request(normalised, result.ContinuationPoint))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            problems.append(f"The continuation point could not be released: {exc}.")

    return HistoryResult(
        node_id=normalised,
        status=status,
        samples=samples,
        continuation=continuation,
        problems=tuple(problems),
    )


__all__ = ["build_history_request", "read_history"]
