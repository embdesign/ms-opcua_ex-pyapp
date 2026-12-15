"""Node management: add one node, delete one node, through one guarded path.

Every node change in this application goes through this module. Both senders take a
keyword-only :class:`~opcua_workbench.models.WriteAuthority` with no default, and
each sends exactly one request: one ``AddNodesItem`` or one ``DeleteNodesItem``. No
batch, no retry, no cascade and no rollback.

The rules this module keeps:

* **Preview reads first.** A preview resolves the parent (or the node to delete),
  its class and its existing children so the operator sees the impact before sending.
* **Bounded scope.** This build adds an Object (BaseObjectType, Organizes) or a
  Variable (BaseDataVariableType, HasComponent) with one built-in scalar DataType;
  it refuses anything else by name. It refuses to delete a node in namespace 0.
* **One send, never retried.** A timeout or a cancelled request is
  ``outcome_unknown``; a server StatusCode refusal is reported by name.
* **Read-back is evidence.** An added node is read back by its server-returned
  NodeId; a deleted node is read back and a still-readable node is reported.
"""

from __future__ import annotations

import asyncio
from typing import Any

from asyncua import ua
from asyncua.ua.uaerrors import UaStatusCodeError

from ..errors import InvalidNodeIdError
from ..models import (
    SUPPORTED_NODE_CLASSES,
    NodeAddPreview,
    NodeAddResult,
    NodeDeletePreview,
    NodeDeleteResult,
    NodeOutcome,
    WriteAuthority,
)
from . import node_reader, write_service
from .node_reader import browse_children, parse_node_id
from .ua_names import parse_qualified_name, status_name

#: Standard reference types and type definitions this build uses.
REFERENCE_TYPE_OBJECT = "Organizes (i=35)"
REFERENCE_TYPE_VARIABLE = "HasComponent (i=47)"
TYPE_DEFINITION_OBJECT = "BaseObjectType (i=58)"
TYPE_DEFINITION_VARIABLE = "BaseDataVariableType (i=63)"

#: CurrentRead | CurrentWrite as bit masks (ua.AccessLevel is bit indices).
_READ_WRITE_ACCESS = (1 << int(ua.AccessLevel.CurrentRead)) | (
    1 << int(ua.AccessLevel.CurrentWrite)
)


def _node_class_name(node_class: str) -> str:
    cleaned = node_class.strip()
    for candidate in SUPPORTED_NODE_CLASSES:
        if candidate.lower() == cleaned.lower():
            return candidate
    return cleaned


def _error_status(exc: UaStatusCodeError) -> str:
    try:
        return status_name(ua.StatusCode(int(exc.code)))
    except (TypeError, ValueError):
        return status_name(exc)


async def prepare_add_node(
    session: Any,
    *,
    parent_id: str,
    browse_name: str,
    node_class: str = "Object",
    requested_id: str = "",
    data_type_name: str = "Double",
    value_text: str = "",
) -> NodeAddPreview:
    """Read the parent once and validate one candidate node; sends nothing."""
    cleaned_class = _node_class_name(node_class)
    warnings: list[str] = []
    parent_text = str(parent_id or "").strip()
    requested_text = str(requested_id or "").strip()
    requested_node: ua.NodeId | None = None
    parent_node: ua.NodeId | None = None
    try:
        parent_node = parse_node_id(parent_text)
    except InvalidNodeIdError as exc:
        return NodeAddPreview(
            parent_id=parent_text,
            browse_name=str(browse_name or "").strip(),
            node_class=cleaned_class,
            requested_id=requested_text,
            problem=str(exc),
        )
    if cleaned_class not in SUPPORTED_NODE_CLASSES:
        return NodeAddPreview(
            parent_id=parent_text,
            browse_name=str(browse_name or "").strip(),
            node_class=cleaned_class,
            requested_id=requested_text,
            problem=(
                "this build adds only an Object or a Variable, not "
                f"{str(node_class).strip() or 'an empty class'}"
            ),
        )
    if not requested_text:
        return NodeAddPreview(
            parent_id=parent_text,
            browse_name=str(browse_name or "").strip(),
            node_class=cleaned_class,
            problem=(
                "a new node needs an explicit requested NodeId in a server namespace, for "
                "example ns=2;s=NewValve"
            ),
        )
    try:
        requested_node = parse_node_id(requested_text)
    except InvalidNodeIdError as exc:
        return NodeAddPreview(
            parent_id=parent_text,
            browse_name=str(browse_name or "").strip(),
            node_class=cleaned_class,
            requested_id=requested_text,
            problem=str(exc),
        )
    try:
        parent_details = await node_reader.read_node_details(session, parent_text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return NodeAddPreview(
            parent_id=parent_text,
            browse_name=str(browse_name or "").strip(),
            node_class=cleaned_class,
            requested_id=requested_text,
            problem=f"the parent node could not be read ({exc})",
        )
    if parent_details.status != "Good":
        return NodeAddPreview(
            parent_id=parent_text,
            browse_name=str(browse_name or "").strip(),
            node_class=cleaned_class,
            requested_id=requested_text,
            problem=f"the parent node could not be read ({parent_details.status})",
        )
    default_namespace = (
        requested_node.NamespaceIndex if requested_node is not None else parent_node.NamespaceIndex
    )
    try:
        plain_browse_name, browse_namespace = parse_qualified_name(browse_name, default_namespace)
    except ValueError as exc:
        return NodeAddPreview(
            parent_id=parent_text,
            browse_name=str(browse_name or "").strip(),
            node_class=cleaned_class,
            requested_id=requested_text,
            parent_browse_name=parent_details.browse_name,
            problem=str(exc),
        )

    qualified_browse = (
        f"{browse_namespace}:{plain_browse_name}" if browse_namespace else plain_browse_name
    )
    try:
        children = await browse_children(session, parent_text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        warnings.append(
            f"the parent's children could not be browsed ({exc}); a duplicate browse name "
            "was not checked"
        )
    else:
        for child in children:
            if child.browse_name == qualified_browse:
                return NodeAddPreview(
                    parent_id=parent_text,
                    browse_name=plain_browse_name,
                    node_class=cleaned_class,
                    browse_namespace=browse_namespace,
                    requested_id=requested_text,
                    parent_browse_name=parent_details.browse_name,
                    problem=f"the parent already has a child named {qualified_browse!r}",
                )

    reference_type = (
        REFERENCE_TYPE_VARIABLE if cleaned_class == "Variable" else REFERENCE_TYPE_OBJECT
    )
    type_definition = (
        TYPE_DEFINITION_VARIABLE if cleaned_class == "Variable" else TYPE_DEFINITION_OBJECT
    )
    data_type_id: int | None = None
    typed_value_text = ""
    if cleaned_class == "Variable":
        data_type_id = write_service.builtin_type_id(data_type_name)
        if data_type_id is None:
            return NodeAddPreview(
                parent_id=parent_text,
                browse_name=plain_browse_name,
                node_class=cleaned_class,
                browse_namespace=browse_namespace,
                requested_id=requested_text,
                data_type_name=str(data_type_name or ""),
                reference_type=reference_type,
                type_definition=type_definition,
                parent_browse_name=parent_details.browse_name,
                problem=(
                    f"this build types a new Variable for the OPC UA built-in DataTypes only, "
                    f"not {str(data_type_name).strip() or 'an empty DataType'}"
                ),
                warnings=tuple(warnings),
            )
        label = write_service.builtin_name(data_type_id)
        typed_value_text = str(value_text or "")
        try:
            write_service.parse_value(
                typed_value_text, data_type_id, -1, data_type_label=label
            )
        except ValueError as exc:
            return NodeAddPreview(
                parent_id=parent_text,
                browse_name=plain_browse_name,
                node_class=cleaned_class,
                browse_namespace=browse_namespace,
                requested_id=requested_text,
                data_type_name=label,
                data_type_id=data_type_id,
                value_text=typed_value_text,
                reference_type=reference_type,
                type_definition=type_definition,
                parent_browse_name=parent_details.browse_name,
                problem=f"the initial value could not be typed: {exc}",
                warnings=tuple(warnings),
            )
    else:
        if str(value_text or "").strip():
            warnings.append(
                "an Object has no DataType or value; the DataType and value fields are ignored"
            )
    if requested_node is not None and requested_node.NamespaceIndex == 0:
        warnings.append(
            "the requested NodeId is in namespace 0 (the standard address space); a server "
            "may refuse it or treat it as a standard node"
        )
    if parent_details.node_class not in ("Object", "Variable", ""):
        warnings.append(
            f"the parent's NodeClass is {parent_details.node_class}; a server may refuse the "
            "reference"
        )
    return NodeAddPreview(
        parent_id=parent_text,
        browse_name=plain_browse_name,
        node_class=cleaned_class,
        browse_namespace=browse_namespace,
        requested_id=requested_node.to_string() if requested_node is not None else "",
        data_type_name=write_service.builtin_name(data_type_id) if data_type_id is not None else "",
        data_type_id=data_type_id,
        value_text=typed_value_text,
        reference_type=reference_type,
        type_definition=type_definition,
        parent_browse_name=parent_details.browse_name,
        warnings=tuple(warnings),
    )


def _build_add_item(preview: NodeAddPreview) -> ua.AddNodesItem:
    if not preview.can_send:
        raise ValueError(f"The node {preview.browse_name!r} cannot be added: {preview.problem}")
    item = ua.AddNodesItem()
    item.ParentNodeId = parse_node_id(preview.parent_id)
    if preview.node_class == "Variable":
        item.ReferenceTypeId = ua.NodeId(ua.ObjectIds.HasComponent)
        type_definition = ua.NodeId(ua.ObjectIds.BaseDataVariableType)
        item.NodeClass = ua.NodeClass.Variable
        attributes = ua.VariableAttributes()
        attributes.DisplayName = ua.LocalizedText(preview.browse_name)
        attributes.DataType = ua.NodeId(int(preview.data_type_id or 0))
        attributes.ValueRank = -1
        attributes.AccessLevel = _READ_WRITE_ACCESS
        attributes.UserAccessLevel = _READ_WRITE_ACCESS
        payload = write_service.parse_value(
            preview.value_text, preview.data_type_id, -1, data_type_label=preview.data_type_name
        )
        attributes.Value = ua.Variant(
            payload, ua.VariantType(int(preview.data_type_id or 0)), is_array=False
        )
        item.NodeAttributes = attributes
    else:
        item.ReferenceTypeId = ua.NodeId(ua.ObjectIds.Organizes)
        type_definition = ua.NodeId(ua.ObjectIds.BaseObjectType)
        item.NodeClass = ua.NodeClass.Object
        attributes = ua.ObjectAttributes()
        attributes.DisplayName = ua.LocalizedText(preview.browse_name)
        item.NodeAttributes = attributes
    item.RequestedNewNodeId = (
        parse_node_id(preview.requested_id) if preview.requested_id else ua.NodeId()
    )
    item.BrowseName = ua.QualifiedName(preview.browse_name, preview.browse_namespace)
    item.TypeDefinition = type_definition
    return item


async def send_prepared_add(
    session: Any, preview: NodeAddPreview, *, authorization: WriteAuthority
) -> NodeAddResult:
    """Send one prepared AddNodes item once and read the added node back."""
    authority = authorization.describe()
    if not preview.can_send:
        raise ValueError(f"The node {preview.browse_name!r} cannot be added: {preview.problem}")
    item = _build_add_item(preview)
    try:
        results = await session.add_nodes([item])
    except TimeoutError:
        return NodeAddResult(
            parent_id=preview.parent_id,
            browse_name=preview.qualified_browse_name(),
            requested_id=preview.requested_id,
            outcome=NodeOutcome.OUTCOME_UNKNOWN,
            status="timeout",
            authority=authority,
            notes=("no answer arrived; the node may still have been added, so read the parent first",),
        )
    except UaStatusCodeError as exc:
        return NodeAddResult(
            parent_id=preview.parent_id,
            browse_name=preview.qualified_browse_name(),
            requested_id=preview.requested_id,
            outcome=NodeOutcome.REFUSED,
            status=_error_status(exc),
            authority=authority,
        )
    result = results[0] if results else None
    status = result.StatusCode if result is not None else ua.StatusCode(ua.StatusCodes.BadUnexpectedError)
    if result is None or not status.is_good():
        notes = () if result is not None else ("the server returned no add result",)
        return NodeAddResult(
            parent_id=preview.parent_id,
            browse_name=preview.qualified_browse_name(),
            requested_id=preview.requested_id,
            outcome=NodeOutcome.REFUSED,
            status=status_name(status),
            authority=authority,
            notes=notes,
        )
    added = result.AddedNodeId
    added_id = added.to_string() if added is not None else ""
    notes: list[str] = []
    read_back = ""
    if not added_id:
        notes.append("the server returned Good without an AddedNodeId; the node cannot be read back")
    else:
        try:
            details = await node_reader.read_node_details(session, added_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            notes.append(f"the added node could not be read back ({exc})")
        else:
            if details.status == "Good":
                read_back = f"{details.browse_name} ({details.node_class})"
                if details.node_class == "Variable" and details.value_text:
                    read_back += f" = {details.value_text}"
                if details.browse_name != preview.qualified_browse_name():
                    notes.append(
                        "the server reports another browse name; the added NodeId is the "
                        "server's answer"
                    )
                if details.node_class != preview.node_class:
                    notes.append(
                        f"the server reports NodeClass {details.node_class}; the read-back is "
                        "evidence, not proof"
                    )
            else:
                notes.append(
                    f"the added node could not be read back ({details.status}); the server "
                    "accepted the add"
                )
    return NodeAddResult(
        parent_id=preview.parent_id,
        browse_name=preview.qualified_browse_name(),
        requested_id=preview.requested_id,
        outcome=NodeOutcome.CREATED,
        status=status_name(status),
        added_id=added_id,
        read_back=read_back,
        authority=authority,
        notes=tuple(notes),
    )


async def prepare_delete_node(session: Any, node_id: str) -> NodeDeletePreview:
    """Read the node and its children once and describe what deleting it touches."""
    text = str(node_id or "").strip()
    try:
        parsed = parse_node_id(text)
    except InvalidNodeIdError as exc:
        return NodeDeletePreview(node_id=text, problem=str(exc))
    if parsed.NamespaceIndex == 0:
        return NodeDeletePreview(
            node_id=text,
            problem=(
                "this build refuses to delete a node in namespace 0 (the standard address space)"
            ),
        )
    try:
        details = await node_reader.read_node_details(session, text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return NodeDeletePreview(node_id=text, problem=f"the node could not be read ({exc})")
    if details.status != "Good":
        return NodeDeletePreview(
            node_id=text,
            problem=f"the node could not be read ({details.status})",
        )
    try:
        children = await browse_children(session, text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return NodeDeletePreview(
            node_id=text,
            browse_name=details.browse_name,
            display_name=details.display_name,
            node_class=details.node_class,
            problem=(
                f"the node's children could not be browsed ({exc}); this build refuses to "
                "delete a node whose impact it cannot describe"
            ),
        )
    warnings: list[str] = [
        "the server removes references from other nodes to this node "
        "(DeleteTargetReferences=true); nothing can be undone"
    ]
    if children:
        warnings.append(
            f"the node has {len(children)} child node(s); they are not deleted and may be left "
            "without a parent"
        )
    return NodeDeletePreview(
        node_id=text,
        browse_name=details.browse_name,
        display_name=details.display_name,
        node_class=details.node_class,
        child_count=len(children),
        warnings=tuple(warnings),
    )


async def send_prepared_delete(
    session: Any, preview: NodeDeletePreview, *, authorization: WriteAuthority
) -> NodeDeleteResult:
    """Send one prepared DeleteNodes item once and read the node back as evidence."""
    authority = authorization.describe()
    if not preview.can_send:
        raise ValueError(f"The node {preview.node_id} cannot be deleted: {preview.problem}")
    item = ua.DeleteNodesItem()
    item.NodeId = parse_node_id(preview.node_id)
    item.DeleteTargetReferences = True
    params = ua.DeleteNodesParameters()
    params.NodesToDelete = [item]
    try:
        results = await session.delete_nodes(params)
    except TimeoutError:
        return NodeDeleteResult(
            node_id=preview.node_id,
            outcome=NodeOutcome.OUTCOME_UNKNOWN,
            status="timeout",
            authority=authority,
            notes=("no answer arrived; the node may still have been deleted, so read it first",),
        )
    except UaStatusCodeError as exc:
        return NodeDeleteResult(
            node_id=preview.node_id,
            outcome=NodeOutcome.REFUSED,
            status=_error_status(exc),
            authority=authority,
        )
    status = results[0] if results else ua.StatusCode(ua.StatusCodes.BadUnexpectedError)
    if not status.is_good():
        notes = () if results else ("the server returned no delete result",)
        return NodeDeleteResult(
            node_id=preview.node_id,
            outcome=NodeOutcome.REFUSED,
            status=status_name(status),
            authority=authority,
            notes=notes,
        )
    notes: list[str] = []
    read_back = ""
    try:
        details = await node_reader.read_node_details(session, preview.node_id)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        notes.append(f"the node could not be read back after the delete ({exc})")
    else:
        if details.status == "Good":
            read_back = f"the node still reads as {details.browse_name} ({details.node_class})"
            notes.append(
                "the server accepted the delete but the node still reads back; the read-back is "
                "evidence, not proof"
            )
        else:
            read_back = f"read-back status {details.status}"
    return NodeDeleteResult(
        node_id=preview.node_id,
        outcome=NodeOutcome.DELETED,
        status=status_name(status),
        authority=authority,
        read_back=read_back,
        notes=tuple(notes),
    )


__all__ = [
    "REFERENCE_TYPE_OBJECT",
    "REFERENCE_TYPE_VARIABLE",
    "TYPE_DEFINITION_OBJECT",
    "TYPE_DEFINITION_VARIABLE",
    "prepare_add_node",
    "prepare_delete_node",
    "send_prepared_add",
    "send_prepared_delete",
]
