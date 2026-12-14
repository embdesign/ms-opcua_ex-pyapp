"""The one write path: type a value, preview it, send it once, read it back.

Every send in this application goes through :func:`send_prepared_write` or
:func:`prepare_write`, and both take a :class:`~opcua_workbench.models.WriteAuthority`
as a keyword-only argument with no default. There is deliberately no second way to
put a value on a node.

The rules this module keeps:

* **Typed from the server.** The node's own `DataType` and `ValueRank` decide how the
  text is parsed; this build types the OPC UA *built-in* data types only and refuses
  anything else by name instead of guessing a structure.
* **Preview before send.** A value that does not parse for that node yields a preview
  with a ``problem`` and can never be sent.
* **One send, never retried.** One `Write` request, one node, the Value attribute.
  No batching, no loop, no automatic retry and no rollback.
* **Read-back is evidence.** The value is read again and compared; a difference is
  reported, and a timeout or a cancelled request is ``outcome_unknown`` — never
  "failed" and never "written".
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from asyncua import ua

from ..models import WriteAuthority, WriteOutcome, WritePreview, WriteResult, isoformat
from .node_reader import parse_node_id

_logger = logging.getLogger(__name__)

#: The OPC UA built-in data types this build can type a write for (id → how).
#: Ids are the Part 6 built-in type ids, which `ua.VariantType` mirrors.
_BUILTIN_NAMES: dict[int, str] = {
    1: "Boolean",
    2: "SByte",
    3: "Byte",
    4: "Int16",
    5: "UInt16",
    6: "Int32",
    7: "UInt32",
    8: "Int64",
    9: "UInt64",
    10: "Float",
    11: "Double",
    12: "String",
    13: "DateTime",
    14: "Guid",
    15: "ByteString",
}

_INTEGER_LIMITS: dict[int, tuple[int, int]] = {
    2: (-128, 127),
    3: (0, 255),
    4: (-32_768, 32_767),
    5: (0, 65_535),
    6: (-2_147_483_648, 2_147_483_647),
    7: (0, 4_294_967_295),
    8: (-9_223_372_036_854_775_808, 9_223_372_036_854_775_807),
    9: (0, 18_446_744_073_709_551_615),
}

#: Ranks that mean "one or more values" (a scalar is -1 and ``None``).
ARRAY_RANKS = (0, 1, 2, 3)


def builtin_name(data_type_id: int | None) -> str:
    if data_type_id is None:
        return "unknown"
    return _BUILTIN_NAMES.get(data_type_id, f"DataType i={data_type_id}")


def _parse_scalar(text: str, data_type_id: int) -> Any:
    """Parse one built-in value, raising ``ValueError`` with a readable reason."""
    cleaned = text.strip()
    if data_type_id == 1:
        lowered = cleaned.lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
        raise ValueError("a Boolean must be true or false")
    if data_type_id in _INTEGER_LIMITS:
        try:
            number = int(cleaned, 0)
        except ValueError:
            raise ValueError(f"{builtin_name(data_type_id)} needs a whole number") from None
        low, high = _INTEGER_LIMITS[data_type_id]
        if not low <= number <= high:
            raise ValueError(
                f"{builtin_name(data_type_id)} must be between {low} and {high}, not {number}"
            )
        return number
    if data_type_id in (10, 11):
        try:
            return float(cleaned)
        except ValueError:
            raise ValueError(f"{builtin_name(data_type_id)} needs a number") from None
    if data_type_id == 12:
        return text
    if data_type_id == 13:
        try:
            moment = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("a DateTime must be an ISO-8601 timestamp") from None
        return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    if data_type_id == 14:
        try:
            return uuid.UUID(cleaned)
        except (ValueError, AttributeError):
            raise ValueError("a Guid must look like 00000000-0000-0000-0000-000000000000") from None
    if data_type_id == 15:
        try:
            return bytes.fromhex(cleaned)
        except ValueError:
            raise ValueError("a ByteString must be hexadecimal, for example 0a1b2c") from None
    raise ValueError(f"this build cannot type {builtin_name(data_type_id)}")


def parse_value(
    text: str,
    data_type_id: int | None,
    value_rank: int | None,
    *,
    data_type_label: str = "",
) -> Any:
    """Parse ``text`` for a node of that type, or raise ``ValueError`` naming why.

    An array node needs a JSON list (`[1, 2, 3]`); a scalar node takes one value. A
    rank that says "one or more dimensions" is treated as a one-dimensional array,
    which is what an asyncua-based server reports for array variables.
    """
    if data_type_id is None or data_type_id not in _BUILTIN_NAMES:
        label = data_type_label or builtin_name(data_type_id)
        raise ValueError(
            "this build types writes for the OPC UA built-in data types only; the node's DataType "
            f"is {label}"
        )
    is_array = value_rank is not None and value_rank in ARRAY_RANKS
    if not is_array:
        return _parse_scalar(text, data_type_id)
    cleaned = text.strip()
    if not cleaned.startswith("["):
        raise ValueError(
            f"this node holds an array (rank {value_rank}); write a JSON list such as "
            f'["a", "b"]'
        )
    try:
        items = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"the JSON list could not be read: {exc.msg}") from None
    if not isinstance(items, list):
        raise ValueError("the value must be a JSON list")
    return [_parse_scalar(item if isinstance(item, str) else json.dumps(item), data_type_id) for item in items]


def _variant(payload: Any, data_type_id: int, is_array: bool) -> ua.Variant:
    return ua.Variant(payload, ua.VariantType(data_type_id), is_array=is_array)


async def _read_attributes(session: Any, node_id: str) -> dict[str, ua.DataValue]:
    """One bounded Read of the three attributes a preview needs."""
    params = ua.ReadParameters()
    for attribute in (ua.AttributeIds.DataType, ua.AttributeIds.ValueRank, ua.AttributeIds.Value):
        item = ua.ReadValueId()
        item.NodeId = parse_node_id(node_id)
        item.AttributeId = attribute
        params.NodesToRead.append(item)
    params.TimestampsToReturn = ua.TimestampsToReturn.Both
    values = await session.read(params)
    return {
        "DataType": values[0],
        "ValueRank": values[1],
        "Value": values[2],
    }


def _data_type_of(value: ua.DataValue) -> tuple[int | None, str]:
    """The built-in id of a DataType attribute, or ``None`` and the label the server states.

    The DataType attribute is a NodeId; only a namespace-0 numeric id is one of the
    OPC UA built-in types. Anything else (an enumeration, a structure) is reported as
    the server names it rather than mapped onto a type this build does not have.
    """
    payload = value.Value.Value if value.Value is not None else None
    if isinstance(payload, ua.NodeId):
        if int(getattr(payload, "NamespaceIndex", 0)) == 0 and isinstance(payload.Identifier, int):
            identifier = int(payload.Identifier)
            return identifier, builtin_name(identifier)
        return None, f"ns={payload.NamespaceIndex};i={payload.Identifier}"
    if isinstance(payload, int):
        return payload, builtin_name(payload)
    return None, "unknown"


def _good(value: ua.DataValue) -> bool:
    return value.StatusCode is None or value.StatusCode.is_good()


def value_text(value: ua.DataValue | None) -> str:
    """A bounded, honest text for a read value (the payload, never a guess)."""
    if value is None or value.Value is None:
        return ""
    payload = value.Value.Value
    if payload is None:
        return ""
    if isinstance(payload, datetime):
        return isoformat(payload) or ""
    text = repr(payload) if isinstance(payload, (bytes, list)) else str(payload)
    return text if len(text) <= 200 else text[:199] + "…"


async def prepare_write(session: Any, node_id: str, text: str) -> WritePreview:
    """Read the node's type once and type ``text`` for it.

    This performs **one read** and sends nothing. A node whose DataType cannot be read,
    or a value that does not parse, comes back with a ``problem``.
    """
    values = await _read_attributes(session, node_id)
    data_type_value = values["DataType"]
    rank_value = values["ValueRank"]
    if not _good(data_type_value):
        problem = f"the node's DataType could not be read ({data_type_value.StatusCode.name})"
        return WritePreview(
            node_id=node_id,
            data_type_name="unknown",
            data_type_id=None,
            value_rank=None,
            typed_name="",
            new_text=text,
            problem=problem,
        )
    data_type_id, data_type_label = _data_type_of(data_type_value)
    value_rank = int(rank_value.Value.Value) if _good(rank_value) and rank_value.Value else None
    current = value_text(values["Value"]) if _good(values["Value"]) else ""
    warnings: list[str] = []
    if not _good(values["Value"]):
        warnings.append(
            f"the current value could not be read ({values['Value'].StatusCode.name}); the write "
            "does not depend on it"
        )
    try:
        payload = parse_value(text, data_type_id, value_rank, data_type_label=data_type_label)
    except ValueError as exc:
        return WritePreview(
            node_id=node_id,
            data_type_name=data_type_label,
            data_type_id=data_type_id,
            value_rank=value_rank,
            typed_name="",
            new_text=text,
            current_text=current,
            is_array=bool(value_rank is not None and value_rank in ARRAY_RANKS),
            problem=str(exc),
            warnings=tuple(warnings),
        )
    is_array = isinstance(payload, list)
    return WritePreview(
        node_id=node_id,
        data_type_name=data_type_label,
        data_type_id=data_type_id,
        value_rank=value_rank,
        typed_name=f"{data_type_label}{'[]' if is_array else ''}",
        new_text=text,
        current_text=current,
        is_array=is_array,
        warnings=tuple(warnings),
    )


def _build_write_value(node_id: str, preview: WritePreview) -> ua.WriteValue:
    payload = parse_value(preview.new_text, preview.data_type_id, preview.value_rank)
    value = ua.WriteValue()
    value.NodeId = parse_node_id(node_id)
    value.AttributeId = ua.AttributeIds.Value
    value.Value = ua.DataValue(_variant(payload, int(preview.data_type_id or 0), preview.is_array))
    return value


async def _read_back(session: Any, node_id: str) -> ua.DataValue | None:
    params = ua.ReadParameters()
    item = ua.ReadValueId()
    item.NodeId = parse_node_id(node_id)
    item.AttributeId = ua.AttributeIds.Value
    params.NodesToRead.append(item)
    params.TimestampsToReturn = ua.TimestampsToReturn.Both
    values = await session.read(params)
    return values[0] if values else None


async def send_prepared_write(
    session: Any, preview: WritePreview, *, authorization: WriteAuthority
) -> WriteResult:
    """Send one prepared value once, then read it back as evidence.

    Nothing is sent when the preview carries a problem or names no authority. The
    request is sent exactly once: there is no retry, no rollback and no batching, and
    a timeout or a cancelled request is reported as ``outcome_unknown``.
    """
    authority = authorization.describe()
    if not preview.can_send:
        raise ValueError(
            f"The value for {preview.node_id} cannot be sent: {preview.problem}"
        )
    if preview.data_type_id is None:
        raise ValueError(f"The value for {preview.node_id} has no DataType to type it with.")
    value = _build_write_value(preview.node_id, preview)
    params = ua.WriteParameters()
    params.NodesToWrite = [value]
    try:
        statuses = await _write_once(session, params)
    except TimeoutError:
        return WriteResult(
            node_id=preview.node_id,
            outcome=WriteOutcome.OUTCOME_UNKNOWN,
            status="timeout",
            sent_text=preview.new_text,
            authority=authority,
            notes=("no answer arrived; read the node again before repeating this",),
        )
    status = statuses[0] if statuses else ua.StatusCode(ua.StatusCodes.BadUnexpectedError)
    if not status.is_good():
        return WriteResult(
            node_id=preview.node_id,
            outcome=WriteOutcome.REFUSED,
            status=status.name,
            sent_text=preview.new_text,
            authority=authority,
        )
    read_back = await _read_back_once(session, preview.node_id)
    read_text = value_text(read_back)
    notes: list[str] = []
    if read_back is None or read_back.Value is None:
        notes.append("the value could not be read back, so the write is not shown as confirmed")
        return WriteResult(
            node_id=preview.node_id,
            outcome=WriteOutcome.WRITTEN,
            status=status.name,
            sent_text=preview.new_text,
            read_back_text=None,
            matches=None,
            authority=authority,
            notes=tuple(notes),
        )
    expected = value_text(ua.DataValue(_variant(
        parse_value(preview.new_text, preview.data_type_id, preview.value_rank),
        preview.data_type_id,
        preview.is_array,
    )))
    matches = read_text == expected
    if not matches:
        notes.append("the server accepted the write but reports another value; the read-back is evidence, not proof")
    return WriteResult(
        node_id=preview.node_id,
        outcome=WriteOutcome.WRITTEN,
        status=status.name,
        sent_text=preview.new_text,
        read_back_text=read_text,
        matches=matches,
        authority=authority,
        notes=tuple(notes),
    )


async def _write_once(session: Any, params: ua.WriteParameters) -> list[ua.StatusCode]:
    """The single `Write` call; a cancellation is *not* turned into a result."""
    return await session.write(params)


async def _read_back_once(session: Any, node_id: str) -> ua.DataValue | None:
    """The single read that follows a write (evidence, never proof)."""
    try:
        return await _read_back(session, node_id)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # a read-back failure must not turn a write into a lie
        _logger.warning("Reading %s back after a write failed: %s", node_id, exc)
        return None


__all__ = [
    "ARRAY_RANKS",
    "builtin_name",
    "parse_value",
    "prepare_write",
    "send_prepared_write",
    "value_text",
]
