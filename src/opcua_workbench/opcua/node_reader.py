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

from ..errors import BrowseError, InvalidNodeIdError
from ..models import BrowseOptions, ChildEntry, NodeAttribute, NodeDetails
from .ua_names import localized_text, node_class_name, qualified_name, status_name, value_rank_label

_logger = logging.getLogger(__name__)

#: A single Value must not turn the inspector into an unbounded text dump.
MAX_VALUE_TEXT = 4_000
MAX_ARRAY_ITEMS = 100

_ATTRIBUTE_SPECS: tuple[tuple[ua.AttributeIds, str], ...] = (
    (ua.AttributeIds.NodeClass, "NodeClass"),
    (ua.AttributeIds.BrowseName, "BrowseName"),
    (ua.AttributeIds.DisplayName, "DisplayName"),
    (ua.AttributeIds.Description, "Description"),
    (ua.AttributeIds.DataType, "DataType"),
    (ua.AttributeIds.ValueRank, "ValueRank"),
    (ua.AttributeIds.AccessLevel, "AccessLevel"),
    (ua.AttributeIds.UserAccessLevel, "UserAccessLevel"),
    (ua.AttributeIds.Value, "Value"),
)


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


async def read_node_details(session: Any, node_id: Any) -> NodeDetails:
    """Read the attributes the inspector shows, with per-attribute status."""
    target = parse_node_id(node_id)
    node_text = target.to_string()

    params = ua.ReadParameters()
    params.MaxAge = 0
    params.TimestampsToReturn = ua.TimestampsToReturn.Both
    for attribute_id, _name in _ATTRIBUTE_SPECS:
        value_id = ua.ReadValueId()
        value_id.NodeId = target
        value_id.AttributeId = attribute_id
        params.NodesToRead.append(value_id)

    try:
        results = await session.read(params)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        raise BrowseError(f"Reading the attributes of {node_text} failed: {exc}.") from exc
    if len(results) != len(_ATTRIBUTE_SPECS):
        raise BrowseError(
            f"The server returned {len(results)} attribute result(s) for {len(_ATTRIBUTE_SPECS)} requested; "
            "the reply is incomplete."
        )

    by_name: dict[str, ua.DataValue] = {
        name: value for (_attribute, name), value in zip(_ATTRIBUTE_SPECS, results, strict=True)
    }

    def good(name: str) -> bool:
        value = by_name.get(name)
        return value is not None and value.StatusCode.is_good()

    def text_of(name: str) -> str:
        if not good(name):
            return ""
        return format_value(_variant_value(by_name[name]))

    details = NodeDetails(
        node_id=node_text,
        browse_name=text_of("BrowseName"),
        display_name=text_of("DisplayName"),
        node_class=node_class_name(_variant_value(by_name["NodeClass"])) if good("NodeClass") else "Unspecified",
        data_type=text_of("DataType"),
        value_rank=value_rank_label(text_of("ValueRank")) if good("ValueRank") else "",
        status=status_name(by_name["NodeClass"].StatusCode),
    )

    value = by_name.get("Value")
    if value is not None:
        if value.StatusCode.is_good():
            details.value_text = format_value(_variant_value(value))
            details.source_timestamp = value.SourceTimestamp or None
            details.server_timestamp = value.ServerTimestamp or None
        else:
            details.attributes.append(
                NodeAttribute("Value", "", status_name(value.StatusCode))
            )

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
            f"NodeClass could not be read ({status_name(by_name['NodeClass'].StatusCode)}); "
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
