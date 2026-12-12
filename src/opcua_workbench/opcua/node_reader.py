"""Browse and attribute reads.

Browse talks to ``UaSession.browse``/``browse_next`` directly so the request can
be bounded and the continuation point is released on every path, including
cancellation. ``Node.get_children_descriptions`` in asyncua 2.1.0 does neither
(verified in ``docs/api-verification.md``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from asyncua import ua

from ..defaults import DEFAULT_READ_ATTRIBUTE_CHUNK_NODES
from ..errors import BrowseError, InvalidNodeIdError
from ..models import BrowseOptions, ChildEntry, NodeAttribute, NodeDetails
from .ua_names import localized_text, node_class_name, qualified_name, status_name, value_rank_label

_logger = logging.getLogger(__name__)

#: A single Value must not turn the inspector into an unbounded text dump.
MAX_VALUE_TEXT = 4_000
MAX_ARRAY_ITEMS = 100

#: Attributes every snapshot needs to be useful, cheapest first.
_STRUCTURAL_SPECS: tuple[tuple[ua.AttributeIds, str], ...] = (
    (ua.AttributeIds.NodeClass, "NodeClass"),
    (ua.AttributeIds.BrowseName, "BrowseName"),
    (ua.AttributeIds.DisplayName, "DisplayName"),
    (ua.AttributeIds.DataType, "DataType"),
    (ua.AttributeIds.ValueRank, "ValueRank"),
    (ua.AttributeIds.AccessLevel, "AccessLevel"),
    (ua.AttributeIds.UserAccessLevel, "UserAccessLevel"),
)
_DESCRIPTION_SPEC = (ua.AttributeIds.Description, "Description")
_VALUE_SPEC = (ua.AttributeIds.Value, "Value")


def _attribute_specs(
    *, include_values: bool, include_description: bool
) -> list[tuple[ua.AttributeIds, str]]:
    specs = list(_STRUCTURAL_SPECS)
    if include_description:
        specs.append(_DESCRIPTION_SPEC)
    if include_values:
        specs.append(_VALUE_SPEC)
    return specs


def _chunks(items: list[str], size: int) -> list[list[str]]:
    step = max(1, int(size))
    return [items[start : start + step] for start in range(0, len(items), step)]


def parse_node_id(value: Any) -> ua.NodeId:
    if isinstance(value, ua.NodeId):
        return value
    text = str(value or "").strip()
    if not text:
        raise InvalidNodeIdError(
            "NodeId must not be empty. Expected forms like 'i=85', 'ns=2;i=42' or 'ns=2;s=Temperature'."
        )
    try:
        return ua.NodeId.from_string(text)
    except Exception as exc:
        raise InvalidNodeIdError(
            f"{text!r} is not a NodeId. Expected forms like 'i=85', 'ns=2;i=42' or 'ns=2;s=Temperature'."
        ) from exc


async def _release_continuation_point(session: Any, point: bytes) -> None:
    try:
        params = ua.BrowseNextParameters()
        params.ReleaseContinuationPoints = True
        params.ContinuationPoints = [point]
        await session.browse_next(params)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # pragma: no cover - release is best effort
        _logger.debug("Could not release a continuation point: %s", exc)


async def browse_children(
    session: Any, node_id: Any, options: BrowseOptions | None = None
) -> list[ChildEntry]:
    """Browse one node with a bounded request and explicit continuation handling."""
    settings = options or BrowseOptions()
    params = ua.BrowseParameters()
    params.View.Timestamp = ua.get_win_epoch()
    params.RequestedMaxReferencesPerNode = int(settings.max_references_per_node)
    description = ua.BrowseDescription()
    description.NodeId = parse_node_id(node_id)
    description.BrowseDirection = ua.BrowseDirection[settings.direction]
    description.ReferenceTypeId = parse_node_id(settings.reference_type_id)
    description.IncludeSubtypes = bool(settings.include_subtypes)
    description.NodeClassMask = int(settings.node_class_mask)
    description.ResultMask = ua.BrowseResultMask.All
    params.NodesToBrowse.append(description)

    results = await session.browse(params)
    if not results:
        raise BrowseError("The server returned no browse result for this node.")
    result = results[0]
    if not result.StatusCode.is_good():
        raise BrowseError(f"Browsing this node returned {status_name(result.StatusCode)}.")

    references = list(result.References)
    point = result.ContinuationPoint or b""
    try:
        while point and len(references) < settings.max_references_per_node:
            next_params = ua.BrowseNextParameters()
            next_params.ReleaseContinuationPoints = False
            next_params.ContinuationPoints = [point]
            next_results = await session.browse_next(next_params)
            if not next_results:
                break
            references.extend(next_results[0].References)
            point = next_results[0].ContinuationPoint or b""
    finally:
        if point:
            await _release_continuation_point(session, point)

    capped = references[: settings.max_references_per_node]
    entries = [_child_entry(reference) for reference in capped]
    return _dedupe(entries)


def _child_entry(reference: ua.ReferenceDescription) -> ChildEntry:
    return ChildEntry(
        node_id=reference.NodeId.to_string(),
        browse_name=qualified_name(reference.BrowseName),
        display_name=localized_text(reference.DisplayName),
        node_class=node_class_name(reference.NodeClass),
        reference_type=reference.ReferenceTypeId.to_string(),
        has_children=False,
    )


def _dedupe(entries: list[ChildEntry]) -> list[ChildEntry]:
    """One row per NodeId: a server may return the same child via two reference types."""
    seen: dict[str, ChildEntry] = {}
    for entry in entries:
        existing = seen.get(entry.node_id)
        if existing is None:
            seen[entry.node_id] = entry
        elif existing.reference_type != entry.reference_type:
            existing.reference_type = f"{existing.reference_type}, {entry.reference_type}"
    return list(seen.values())


async def read_value_payloads(
    session: Any,
    node_ids: list[str],
    *,
    chunk_size: int = DEFAULT_READ_ATTRIBUTE_CHUNK_NODES,
) -> dict[str, tuple[Any, str]]:
    """Read the Value attribute of many nodes; returns ``(payload, status)`` per node.

    The payload is the decoded Python value (``None`` when the server answers Good
    with a Null variant); callers decide what a missing fact means.
    """
    normalised = [parse_node_id(item).to_string() for item in node_ids]
    payloads: dict[str, tuple[Any, str]] = {}
    for chunk in _chunks(normalised, chunk_size):
        params = ua.ReadParameters()
        params.MaxAge = 0
        params.TimestampsToReturn = ua.TimestampsToReturn.Neither
        for node_text in chunk:
            value_id = ua.ReadValueId()
            value_id.NodeId = ua.NodeId.from_string(node_text)
            value_id.AttributeId = ua.AttributeIds.Value
            params.NodesToRead.append(value_id)
        try:
            results = await session.read(params)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise BrowseError(f"Reading {len(chunk)} value(s) failed: {exc}.") from exc
        if len(results) != len(chunk):
            raise BrowseError(
                f"The server returned {len(results)} value result(s) for {len(chunk)} requested; "
                "the reply is incomplete."
            )
        for node_text, result in zip(chunk, results, strict=True):
            if result.StatusCode.is_good():
                payloads[node_text] = (_variant_value(result), "Good")
            else:
                payloads[node_text] = (None, status_name(result.StatusCode))
    return payloads


async def read_values(
    session: Any,
    node_ids: list[str],
    *,
    chunk_size: int = DEFAULT_READ_ATTRIBUTE_CHUNK_NODES,
) -> dict[str, tuple[str, str]]:
    """Value text and status per node, for display purposes."""
    payloads = await read_value_payloads(session, node_ids, chunk_size=chunk_size)
    return {node_id: (format_value(payload), status) for node_id, (payload, status) in payloads.items()}


async def read_browse_names(
    session: Any,
    node_ids: list[str],
    *,
    chunk_size: int = DEFAULT_READ_ATTRIBUTE_CHUNK_NODES,
) -> dict[str, str]:
    """BrowseName text per node; a node that cannot be read is simply absent."""
    normalised = [parse_node_id(item).to_string() for item in node_ids]
    names: dict[str, str] = {}
    for chunk in _chunks(normalised, chunk_size):
        params = ua.ReadParameters()
        params.MaxAge = 0
        params.TimestampsToReturn = ua.TimestampsToReturn.Neither
        for node_text in chunk:
            value_id = ua.ReadValueId()
            value_id.NodeId = ua.NodeId.from_string(node_text)
            value_id.AttributeId = ua.AttributeIds.BrowseName
            params.NodesToRead.append(value_id)
        try:
            results = await session.read(params)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise BrowseError(f"Reading {len(chunk)} browse name(s) failed: {exc}.") from exc
        for node_text, result in zip(chunk, results, strict=False):
            if result.StatusCode.is_good():
                names[node_text] = qualified_name(_variant_value(result))
    return names


async def read_snapshots(
    session: Any,
    node_ids: list[str],
    *,
    include_values: bool = True,
    include_description: bool = True,
    chunk_size: int = DEFAULT_READ_ATTRIBUTE_CHUNK_NODES,
) -> dict[str, NodeDetails]:
    """Read the inspector attributes of many nodes in batched Read requests.

    The reply is checked against the requested size: a short reply is an error,
    never a silently incomplete snapshot. Keys are the normalised NodeId text.
    """
    specs = _attribute_specs(include_values=include_values, include_description=include_description)
    names = [name for _attribute, name in specs]
    normalised = [parse_node_id(item).to_string() for item in node_ids]
    snapshots: dict[str, NodeDetails] = {}
    for chunk in _chunks(normalised, chunk_size):
        params = ua.ReadParameters()
        params.MaxAge = 0
        params.TimestampsToReturn = ua.TimestampsToReturn.Both
        for node_text in chunk:
            target = ua.NodeId.from_string(node_text)
            for attribute_id, _name in specs:
                value_id = ua.ReadValueId()
                value_id.NodeId = target
                value_id.AttributeId = attribute_id
                params.NodesToRead.append(value_id)
        try:
            results = await session.read(params)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise BrowseError(f"Reading the attributes of {len(chunk)} node(s) failed: {exc}.") from exc
        expected = len(chunk) * len(specs)
        if len(results) != expected:
            raise BrowseError(
                f"The server returned {len(results)} attribute result(s) for {expected} requested; "
                "the reply is incomplete."
            )
        for position, node_text in enumerate(chunk):
            block = results[position * len(specs) : (position + 1) * len(specs)]
            by_name: dict[str, ua.DataValue] = dict(zip(names, block, strict=True))
            snapshots[node_text] = _snapshot_from_values(node_text, by_name)
    return snapshots


async def read_node_details(session: Any, node_id: Any) -> NodeDetails:
    """Read the attributes the inspector shows, with per-attribute status."""
    target = parse_node_id(node_id).to_string()
    snapshots = await read_snapshots(session, [target], include_values=True, include_description=True)
    details = snapshots.get(target)
    if details is None:  # pragma: no cover - read_snapshots raises instead
        raise BrowseError(f"The server returned no attributes for {target}.")
    return details


def _snapshot_from_values(node_text: str, by_name: dict[str, ua.DataValue]) -> NodeDetails:
    def good(name: str) -> bool:
        value = by_name.get(name)
        return value is not None and value.StatusCode.is_good()

    def text_of(name: str) -> str:
        if not good(name):
            return ""
        return format_value(_variant_value(by_name[name]))

    node_class_value = by_name.get("NodeClass")
    details = NodeDetails(
        node_id=node_text,
        browse_name=text_of("BrowseName"),
        display_name=text_of("DisplayName"),
        node_class=node_class_name(_variant_value(node_class_value)) if good("NodeClass") else "Unspecified",
        data_type=text_of("DataType"),
        value_rank=value_rank_label(text_of("ValueRank")) if good("ValueRank") else "",
        description=text_of("Description"),
        status=(
            status_name(node_class_value.StatusCode) if node_class_value is not None else "BadNoResult"
        ),
    )

    value = by_name.get("Value")
    if value is not None:
        if value.StatusCode.is_good():
            details.value_text = format_value(_variant_value(value))
            details.source_timestamp = value.SourceTimestamp or None
            details.server_timestamp = value.ServerTimestamp or None
        else:
            details.attributes.append(NodeAttribute("Value", "", status_name(value.StatusCode)))

    for name in ("Description", "AccessLevel", "UserAccessLevel"):
        attribute = by_name.get(name)
        if attribute is None:
            continue
        if attribute.StatusCode.is_good():
            value_text = _decode_access_level(_variant_value(attribute)) if "AccessLevel" in name else text_of(name)
            details.attributes.append(NodeAttribute(name, value_text))
        else:
            details.attributes.append(NodeAttribute(name, "", status_name(attribute.StatusCode)))

    if details.value_rank.startswith(("-2", "0", "1")) and good("Value"):
        details.notes.append("The value is an array; the inspector shows a bounded excerpt.")
    if not good("NodeClass"):
        details.notes.append(
            f"NodeClass could not be read ({status_name(node_class_value.StatusCode)}); "
            "the attributes shown are those the server answered."
        )
    return details


def _variant_value(value: ua.DataValue) -> Any:
    raw = value.Value
    return raw.Value if isinstance(raw, ua.Variant) else raw


def _decode_access_level(value: Any) -> str:
    try:
        level = int(value)
    except (TypeError, ValueError):
        return str(value)
    try:
        names = sorted(item.name for item in ua.AccessLevel.parse_bitfield(level))
    except Exception:  # pragma: no cover - defensive against an unexpected enum shape
        names = []
    return f"{level} ({', '.join(names)})" if names else str(level)


def format_value(value: Any) -> str:
    """JSON-safe-ish text for any value the server may return, bounded in size."""
    if isinstance(value, ua.Variant):
        return format_value(value.Value)
    if isinstance(value, (bytes, bytearray)):
        prefix = bytes(value[:64]).hex()
        suffix = "…" if len(value) > 64 else ""
        return f"{len(value)} byte(s): {prefix}{suffix}"
    if isinstance(value, list):
        shown = [format_value(item) for item in value[:MAX_ARRAY_ITEMS]]
        suffix = f", … {len(value) - MAX_ARRAY_ITEMS} more" if len(value) > MAX_ARRAY_ITEMS else ""
        text = "[" + ", ".join(shown) + suffix + "]"
    elif isinstance(value, ua.LocalizedText):
        text = localized_text(value)
    elif isinstance(value, ua.QualifiedName):
        text = qualified_name(value)
    elif isinstance(value, ua.NodeId):
        text = value.to_string()
    elif isinstance(value, ua.ExtensionObject):
        text = f"ExtensionObject ({value.TypeId.to_string()})"
    else:
        text = str(value)
    return text if len(text) <= MAX_VALUE_TEXT else text[:MAX_VALUE_TEXT] + "…"
