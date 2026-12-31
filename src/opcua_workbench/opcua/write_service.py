"""The one write path: type a value, preview it, send it once, read it back.

Every send in this application goes through this module: values
(:func:`prepare_write` → :func:`send_prepared_write`) and method calls
(:func:`prepare_call` → :func:`send_prepared_call`). Both take a
:class:`~opcua_workbench.models.WriteAuthority` as a keyword-only argument with no
default. There is deliberately no second way to change a server.

The rules this module keeps:

* **Typed from the server.** A node's own `DataType` and `ValueRank` decide how the text
  is parsed, and a method's own `InputArguments` decide what it accepts; this build
  types the OPC UA *built-in* data types only and refuses anything else by name.
* **Preview before send.** A value or argument list that does not parse yields a preview
  with a ``problem`` and can never be sent.
* **One send, never retried.** One `Write` (one node, the Value attribute) or one
  `Call` request. No batching, no loop, no automatic retry and no rollback.
* **Read-back is evidence.** A written value is read again and compared; a call reports
  what the server answered (status and output arguments). A timeout or a cancelled
  request is ``outcome_unknown`` — never "failed" and never "completed".
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from asyncua import ua

from ..models import (
    METADATA_ATTRIBUTES,
    CallOutcome,
    CallPreview,
    CallResult,
    MetadataPreview,
    MetadataResult,
    RestorePreview,
    WriteAuthority,
    WriteOutcome,
    WritePreview,
    WriteResult,
    isoformat,
)
from .node_reader import browse_children, parse_node_id
from .ua_names import parse_qualified_name, qualified_name, status_name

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


def builtin_type_id(name: str) -> int | None:
    """The built-in id for a DataType name this build can type, case-insensitively."""
    wanted = name.strip().lower()
    for identifier, label in _BUILTIN_NAMES.items():
        if label.lower() == wanted:
            return identifier
    return None


def builtin_type_names() -> tuple[str, ...]:
    """The built-in DataType names this build can type, in id order."""
    return tuple(_BUILTIN_NAMES[identifier] for identifier in sorted(_BUILTIN_NAMES))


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
    restorable = (
        restorable_text(values["Value"], data_type_id, value_rank)
        if _good(values["Value"])
        else ""
    )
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
            restorable_text=restorable,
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
        restorable_text=restorable,
        is_array=is_array,
        warnings=tuple(warnings),
    )


_JSON_LITERAL_TYPES = frozenset(_INTEGER_LIMITS) | {1, 10, 11}


def _scalar_text(payload: Any, data_type_id: int) -> str:
    """One built-in scalar as the text :func:`parse_value` accepts; raises ``ValueError``."""
    if data_type_id == 1:
        if not isinstance(payload, bool):
            raise ValueError("the value is not a Boolean")
        return "true" if payload else "false"
    if data_type_id in _INTEGER_LIMITS:
        if isinstance(payload, bool) or not isinstance(payload, int):
            raise ValueError("the value is not a whole number")
        return str(payload)
    if data_type_id in (10, 11):
        if isinstance(payload, bool) or not isinstance(payload, (int, float)):
            raise ValueError("the value is not a number")
        return repr(float(payload))
    if data_type_id == 12:
        if not isinstance(payload, str):
            raise ValueError("the value is not a String")
        return payload
    if data_type_id == 13:
        if not isinstance(payload, datetime):
            raise ValueError("the value is not a DateTime")
        return isoformat(payload) or ""
    if data_type_id == 14:
        if not isinstance(payload, uuid.UUID):
            raise ValueError("the value is not a Guid")
        return str(payload)
    if data_type_id == 15:
        if not isinstance(payload, (bytes, bytearray)):
            raise ValueError("the value is not a ByteString")
        return bytes(payload).hex()
    raise ValueError(f"this build cannot type {builtin_name(data_type_id)}")


def restorable_text(
    value: ua.DataValue | None, data_type_id: int | None, value_rank: int | None
) -> str:
    """The value a node holds now as the exact text :func:`parse_value` accepts back.

    Empty when the value cannot be read, is a type this build does not type, or has a
    shape it cannot write back: an explicit restore is offered only for a value this
    client can type again. A String comes back as it is; an array is the JSON list the
    array parse expects.
    """
    if value is None or value.Value is None or data_type_id is None:
        return ""
    if data_type_id not in _BUILTIN_NAMES:
        return ""
    payload = value.Value.Value
    if payload is None:
        return ""
    if value_rank is None or value_rank not in ARRAY_RANKS:
        try:
            return _scalar_text(payload, data_type_id)
        except ValueError:
            return ""
    if not isinstance(payload, list):
        return ""
    items: list[Any] = []
    for item in payload:
        try:
            text = _scalar_text(item, data_type_id)
            items.append(
                json.loads(text) if data_type_id in _JSON_LITERAL_TYPES else text
            )
        except (ValueError, json.JSONDecodeError):
            return ""
    return json.dumps(items)


async def prepare_restore(
    session: Any, node_id: str, previous_text: str, *, previous_source: str = ""
) -> RestorePreview:
    """Type a value this client read before a write again; reads once, sends nothing.

    A restore is not a second write path: it produces the same :class:`WritePreview`
    that :func:`prepare_write` does, so the value is typed from the node's own DataType
    and the one sender sends it. A value that no longer types (a changed DataType, or a
    text this build cannot parse) comes back with a ``problem``.
    """
    preview = await prepare_write(session, node_id, previous_text)
    return RestorePreview(
        node_id=node_id,
        previous_text=previous_text,
        write=preview,
        previous_source=previous_source,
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




# ---------------------------------------------------------------------------
# Metadata writes (the same single write path)
# ---------------------------------------------------------------------------

_METADATA_ATTRIBUTE_IDS: dict[str, Any] = {
    "Description": ua.AttributeIds.Description,
    "DisplayName": ua.AttributeIds.DisplayName,
    "BrowseName": ua.AttributeIds.BrowseName,
}

_METADATA_TYPED_NAMES: dict[str, str] = {
    "Description": "LocalizedText",
    "DisplayName": "LocalizedText",
    "BrowseName": "QualifiedName",
}


def _metadata_attribute_name(name: str) -> str | None:
    cleaned = str(name or "").strip().lower()
    for candidate in METADATA_ATTRIBUTES:
        if candidate.lower() == cleaned:
            return candidate
    return None


def metadata_text(value: ua.DataValue | None) -> str:
    """The readable text of a metadata attribute (LocalizedText or QualifiedName)."""
    if value is None or value.Value is None:
        return ""
    payload = value.Value.Value
    if payload is None:
        return ""
    if isinstance(payload, ua.LocalizedText):
        return str(payload.Text or "")
    if isinstance(payload, ua.QualifiedName):
        return qualified_name(payload)
    return str(payload)


async def _read_metadata_attribute(
    session: Any, node_id: str, attribute_id: ua.AttributeIds
) -> ua.DataValue | None:
    params = ua.ReadParameters()
    item = ua.ReadValueId()
    item.NodeId = parse_node_id(node_id)
    item.AttributeId = attribute_id
    params.NodesToRead.append(item)
    params.TimestampsToReturn = ua.TimestampsToReturn.Both
    values = await session.read(params)
    return values[0] if values else None


async def prepare_metadata_write(
    session: Any, node_id: str, attribute: str, text: str
) -> MetadataPreview:
    """Read one metadata attribute once and type the new text; sends nothing.

    This build writes Description, DisplayName and BrowseName only. It reads the
    current value so the operator sees it before sending, and refuses an unknown
    attribute or an unreadable one with a ``problem``.
    """
    canonical = _metadata_attribute_name(attribute)
    new_text = str(text)
    if canonical is None:
        return MetadataPreview(
            node_id=node_id,
            attribute=str(attribute or ""),
            current_text="",
            new_text=new_text,
            typed_name="",
            problem=(
                "this build writes only Description, DisplayName or BrowseName, not "
                f"{str(attribute).strip() or 'an empty attribute'}"
            ),
        )
    target = parse_node_id(node_id)
    attribute_id = _METADATA_ATTRIBUTE_IDS[canonical]
    current = await _read_metadata_attribute(session, node_id, attribute_id)
    if current is None or not _good(current):
        status = status_name(current.StatusCode) if current is not None else "no result"
        return MetadataPreview(
            node_id=node_id,
            attribute=canonical,
            current_text="",
            new_text=new_text,
            typed_name=_METADATA_TYPED_NAMES[canonical],
            problem=f"the node's {canonical} could not be read ({status})",
        )
    current_text = metadata_text(current)
    warnings: list[str] = []
    if canonical == "BrowseName":
        payload = current.Value.Value if current.Value is not None else None
        default_namespace = (
            int(payload.NamespaceIndex) if isinstance(payload, ua.QualifiedName) else 0
        )
        try:
            plain, namespace = parse_qualified_name(new_text, default_namespace)
        except ValueError as exc:
            return MetadataPreview(
                node_id=node_id,
                attribute=canonical,
                current_text=current_text,
                new_text=new_text,
                typed_name=_METADATA_TYPED_NAMES[canonical],
                problem=str(exc),
            )
        new_text = f"{namespace}:{plain}" if namespace else plain
    elif not new_text.strip():
        warnings.append(
            "the new text is empty; the read-back will show whether the server kept it"
        )
    if target.NamespaceIndex == 0:
        warnings.append(
            "the node is in namespace 0 (the standard address space); a server may refuse "
            "or treat it as a standard node"
        )
    return MetadataPreview(
        node_id=node_id,
        attribute=canonical,
        current_text=current_text,
        new_text=new_text,
        typed_name=_METADATA_TYPED_NAMES[canonical],
        warnings=tuple(warnings),
    )


def _build_metadata_write_value(preview: MetadataPreview) -> ua.WriteValue:
    value = ua.WriteValue()
    value.NodeId = parse_node_id(preview.node_id)
    value.AttributeId = _METADATA_ATTRIBUTE_IDS[preview.attribute]
    if preview.attribute == "BrowseName":
        plain, namespace = parse_qualified_name(preview.new_text, 0)
        payload = ua.QualifiedName(plain, namespace)
        variant = ua.Variant(payload, ua.VariantType.QualifiedName)
    else:
        payload = ua.LocalizedText(preview.new_text)
        variant = ua.Variant(payload, ua.VariantType.LocalizedText)
    value.Value = ua.DataValue(variant)
    return value


async def _metadata_read_back_once(
    session: Any, node_id: str, attribute_id: ua.AttributeIds
) -> ua.DataValue | None:
    try:
        return await _read_metadata_attribute(session, node_id, attribute_id)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # a read-back failure must not turn a write into a lie
        _logger.warning("Reading %s metadata back after a write failed: %s", node_id, exc)
        return None


async def send_prepared_metadata_write(
    session: Any, preview: MetadataPreview, *, authorization: WriteAuthority
) -> MetadataResult:
    """Send one prepared metadata Write once, then read the attribute back."""
    authority = authorization.describe()
    if not preview.can_send:
        raise ValueError(
            f"The metadata for {preview.node_id} cannot be sent: {preview.problem}"
        )
    if preview.attribute not in _METADATA_ATTRIBUTE_IDS:
        raise ValueError(f"This build cannot write the attribute {preview.attribute!r}.")
    value = _build_metadata_write_value(preview)
    params = ua.WriteParameters()
    params.NodesToWrite = [value]
    try:
        statuses = await _write_once(session, params)
    except TimeoutError:
        return MetadataResult(
            node_id=preview.node_id,
            attribute=preview.attribute,
            outcome=WriteOutcome.OUTCOME_UNKNOWN,
            status="timeout",
            sent_text=preview.new_text,
            authority=authority,
            notes=("no answer arrived; read the node again before repeating this",),
        )
    status = statuses[0] if statuses else ua.StatusCode(ua.StatusCodes.BadUnexpectedError)
    if not status.is_good():
        return MetadataResult(
            node_id=preview.node_id,
            attribute=preview.attribute,
            outcome=WriteOutcome.REFUSED,
            status=status_name(status),
            sent_text=preview.new_text,
            authority=authority,
        )
    read_back = await _metadata_read_back_once(
        session, preview.node_id, _METADATA_ATTRIBUTE_IDS[preview.attribute]
    )
    if read_back is None or not _good(read_back):
        status_text = (
            status_name(read_back.StatusCode)
            if read_back is not None
            else "the read-back was not answered"
        )
        return MetadataResult(
            node_id=preview.node_id,
            attribute=preview.attribute,
            outcome=WriteOutcome.WRITTEN,
            status=status_name(status),
            sent_text=preview.new_text,
            read_back_text=None,
            matches=None,
            authority=authority,
            notes=(
                f"the metadata could not be read back ({status_text}), so the write is not "
                "shown as confirmed",
            ),
        )
    read_text = metadata_text(read_back)
    matches = read_text == preview.new_text
    notes: list[str] = []
    if not matches:
        notes.append(
            "the server accepted the write but reports another value; the read-back is "
            "evidence, not proof"
        )
    return MetadataResult(
        node_id=preview.node_id,
        attribute=preview.attribute,
        outcome=WriteOutcome.WRITTEN,
        status=status_name(status),
        sent_text=preview.new_text,
        read_back_text=read_text,
        matches=matches,
        authority=authority,
        notes=tuple(notes),
    )


# ---------------------------------------------------------------------------
# Method calls (the same single path)
# ---------------------------------------------------------------------------

#: The standard browse name of a method's argument list.
INPUT_ARGUMENTS_NAME = "InputArguments"


def _argument_specs(value: ua.DataValue | None) -> list[Any]:
    """The ``InputArguments`` entries of a method, as the server published them.

    Duck-typed on purpose: asyncua 2.1.0 carries two different ``Argument`` classes
    (``ua.Argument`` and the decoded ``uaprotocol_auto.Argument``), so an
    ``isinstance`` check against either one silently discards what the server sent
    (recorded in ``docs/api-verification.md``).
    """
    if value is None or value.Value is None:
        return []
    payload = value.Value.Value
    if not isinstance(payload, list):
        return []
    return [
        item
        for item in payload
        if hasattr(item, "DataType") and hasattr(item, "ValueRank")
    ]


async def _method_arguments(session: Any, method_id: str) -> tuple[list[Any], list[str]]:
    """Read a method's own ``InputArguments`` property (one browse, one read).

    The property is resolved from the method node's children by its standard browse
    name, never from a NodeId this client invents, and a method that publishes no
    argument list is reported rather than guessed at.
    """
    warnings: list[str] = []
    try:
        children = await browse_children(session, method_id)
    except Exception as exc:  # a browse failure must not look like "no arguments"
        return [], [f"the method's children could not be browsed ({exc})"]
    target = next(
        (child for child in children if child.browse_name.split(":")[-1] == INPUT_ARGUMENTS_NAME),
        None,
    )
    if target is None:
        warnings.append(
            "the method publishes no InputArguments property; it is previewed with no arguments"
        )
        return [], warnings
    params = ua.ReadParameters()
    item = ua.ReadValueId()
    item.NodeId = parse_node_id(target.node_id)
    item.AttributeId = ua.AttributeIds.Value
    params.NodesToRead.append(item)
    params.TimestampsToReturn = ua.TimestampsToReturn.Both
    values = await session.read(params)
    specs = _argument_specs(values[0] if values else None)
    if not specs:
        warnings.append("the method publishes an empty InputArguments list; it takes no arguments")
    return specs, warnings


def _argument_type(spec: Any) -> tuple[int | None, str]:
    """A method argument's declared type, as a built-in id and a label."""
    data_type = spec.DataType
    if isinstance(data_type, ua.NodeId):
        if int(getattr(data_type, "NamespaceIndex", 0)) == 0 and isinstance(
            data_type.Identifier, int
        ):
            identifier = int(data_type.Identifier)
            return identifier, builtin_name(identifier)
        return None, f"ns={data_type.NamespaceIndex};i={data_type.Identifier}"
    if isinstance(data_type, int):
        return data_type, builtin_name(data_type)
    return None, "unknown"


async def prepare_call(
    session: Any, object_id: str, method_id: str, arguments: list[str] | tuple[str, ...] = ()
) -> CallPreview:
    """Type an argument list for one method, or report why it cannot be sent.

    This reads the method's ``InputArguments`` once and sends nothing.
    """
    specs, warnings = await _method_arguments(session, method_id)
    names = tuple(str(spec.Name or "") for spec in specs)
    types: list[str] = []
    if len(arguments) != len(specs):
        problem = (
            f"the method takes {len(specs)} argument(s) but {len(arguments)} were given"
            if specs
            else f"the method publishes no arguments but {len(arguments)} were given"
        )
        return CallPreview(
            object_id=object_id,
            method_id=method_id,
            argument_types=types,
            argument_names=names,
            argument_texts=tuple(arguments),
            problem=problem,
            warnings=tuple(warnings),
        )
    for index, (spec, text) in enumerate(zip(specs, arguments, strict=False)):
        data_type_id, label = _argument_type(spec)
        types.append(label)
        rank = int(spec.ValueRank) if spec.ValueRank is not None else -1
        try:
            parse_value(text, data_type_id, rank, data_type_label=label)
        except ValueError as exc:
            name = names[index] or f"argument {index + 1}"
            return CallPreview(
                object_id=object_id,
                method_id=method_id,
                argument_types=tuple(types),
                argument_names=names,
                argument_texts=tuple(arguments),
                problem=f"{name} ({label}) could not be typed: {exc}",
                warnings=tuple(warnings),
            )
    return CallPreview(
        object_id=object_id,
        method_id=method_id,
        argument_types=tuple(types),
        argument_names=names,
        argument_texts=tuple(arguments),
        warnings=tuple(warnings),
    )


def _build_call_request(object_id: str, method_id: str, arguments: list[Any]) -> ua.CallMethodRequest:
    request = ua.CallMethodRequest()
    request.ObjectId = parse_node_id(object_id)
    request.MethodId = parse_node_id(method_id)
    request.InputArguments = list(arguments)
    return request


def _typed_arguments(preview: CallPreview, specs: list[Any]) -> list[ua.Variant]:
    """Each argument as a ``ua.Variant``: the Call request serialises Variants, not raw values."""
    typed: list[ua.Variant] = []
    for spec, text in zip(specs, preview.argument_texts, strict=False):
        data_type_id, label = _argument_type(spec)
        rank = int(spec.ValueRank) if spec.ValueRank is not None else -1
        payload = parse_value(text, data_type_id, rank, data_type_label=label)
        is_array = isinstance(payload, list)
        typed.append(
            ua.Variant(payload, ua.VariantType(int(data_type_id)), is_array=is_array)
        )
    return typed


async def send_prepared_call(
    session: Any, preview: CallPreview, *, authorization: WriteAuthority
) -> CallResult:
    """Invoke one method once with the previewed arguments.

    A refused call reports the server's StatusCode, a timeout is ``outcome_unknown``,
    and a cancelled call propagates so the caller records it as unknown. There is no
    retry: a method may well have had an effect even when the answer was lost.
    """
    authority = authorization.describe()
    if not preview.can_send:
        raise ValueError(f"The call on {preview.object_id} cannot be sent: {preview.problem}")
    specs, _warnings = await _method_arguments(session, preview.method_id)
    arguments = _typed_arguments(preview, specs)
    request = _build_call_request(preview.object_id, preview.method_id, arguments)
    try:
        results = await session.call([request])
    except TimeoutError:
        return CallResult(
            object_id=preview.object_id,
            method_id=preview.method_id,
            outcome=CallOutcome.OUTCOME_UNKNOWN,
            status="timeout",
            authority=authority,
            notes=("no answer arrived; a method call may still have taken effect",),
        )
    result = results[0] if results else ua.CallMethodResult()
    status = result.StatusCode or ua.StatusCode(ua.StatusCodes.BadUnexpectedError)
    raw_outputs = list(result.OutputArguments or [])
    outputs = tuple(value_text(ua.DataValue(argument)) for argument in raw_outputs)
    payloads = tuple(
        argument.Value if isinstance(argument, ua.Variant) else argument
        for argument in raw_outputs
    )
    if not status.is_good():
        return CallResult(
            object_id=preview.object_id,
            method_id=preview.method_id,
            outcome=CallOutcome.REFUSED,
            status=status.name,
            outputs=outputs,
            output_payloads=payloads,
            authority=authority,
        )
    notes: list[str] = []
    rejected = [
        index
        for index, argument_status in enumerate(result.InputArgumentResults or [])
        if argument_status is not None and not argument_status.is_good()
    ]
    if rejected:
        notes.append(
            "the server flagged input argument(s) "
            + ", ".join(str(index + 1) for index in rejected)
            + " but returned a Good call status"
        )
    return CallResult(
        object_id=preview.object_id,
        method_id=preview.method_id,
        outcome=CallOutcome.CALLED,
        status=status.name,
        outputs=outputs,
        output_payloads=payloads,
        authority=authority,
        notes=tuple(notes),
    )

__all__ = [
    "ARRAY_RANKS",
    "INPUT_ARGUMENTS_NAME",
    "builtin_name",
    "builtin_type_id",
    "builtin_type_names",
    "metadata_text",
    "parse_value",
    "prepare_call",
    "prepare_metadata_write",
    "prepare_restore",
    "prepare_write",
    "restorable_text",
    "send_prepared_call",
    "send_prepared_metadata_write",
    "send_prepared_write",
    "value_text",
]
