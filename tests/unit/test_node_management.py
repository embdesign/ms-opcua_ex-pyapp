"""The one node-management path: preview, one send, read-back evidence."""

from __future__ import annotations

import pytest
from asyncua import ua
from asyncua.ua.uaerrors import UaStatusCodeError

from opcua_workbench.models import (
    NodeAddPreview,
    NodeDeletePreview,
    NodeOutcome,
    WriteAuthority,
)
from opcua_workbench.opcua import node_management
from opcua_workbench.opcua.node_management import (
    prepare_add_node,
    prepare_delete_node,
    send_prepared_add,
    send_prepared_delete,
)

AUTHORITY = WriteAuthority("test:unit", "node management")


class FakeNodeSession:
    """A session that answers reads/browses from a small model and records changes."""

    def __init__(
        self,
        *,
        node_id: str = "ns=2;s=Line1",
        node_class: ua.NodeClass = ua.NodeClass.Object,
        browse_name: str = "2:Line1",
        add_status: int = ua.StatusCodes.Good,
        add_error: Exception | None = None,
        delete_status: int = ua.StatusCodes.Good,
        delete_error: Exception | None = None,
        keep_after_delete: bool = False,
        child_ids: list[tuple[str, str, ua.NodeClass]] | None = None,
    ) -> None:
        namespace, _, name = browse_name.partition(":")
        qualified = (
            ua.QualifiedName(name, int(namespace))
            if namespace.isdigit()
            else ua.QualifiedName(browse_name, 0)
        )
        self.nodes: dict[str, dict] = {
            node_id: {
                "class": node_class,
                "browse": qualified,
                "display": qualified.Name,
                "data_type": ua.NodeId(11, 0),
                "value": ua.Variant(1.5, ua.VariantType.Double),
            }
        }
        self.children: dict[str, list[tuple[str, str, ua.NodeClass]]] = {
            node_id: list(child_ids or [])
        }
        self.add_status = add_status
        self.add_error = add_error
        self.delete_status = delete_status
        self.delete_error = delete_error
        self.keep_after_delete = keep_after_delete
        self.add_items: list[ua.AddNodesItem] = []
        self.delete_params: list[ua.DeleteNodesParameters] = []
        self.add_calls = 0
        self.delete_calls = 0
        self.next_added = ua.NodeId("ServerAssigned", 0)

    async def read(self, params: ua.ReadParameters) -> list[ua.DataValue]:
        out: list[ua.DataValue] = []
        for item in params.NodesToRead:
            key = item.NodeId.to_string()
            entry = self.nodes.get(key)
            if entry is None:
                dv = ua.DataValue()
                dv.StatusCode = ua.StatusCode(ua.StatusCodes.BadNodeIdUnknown)
                out.append(dv)
                continue
            dv = ua.DataValue()
            if item.AttributeId == ua.AttributeIds.NodeClass:
                dv.Value = ua.Variant(int(entry["class"]), ua.VariantType.Int32)
            elif item.AttributeId == ua.AttributeIds.BrowseName:
                dv.Value = ua.Variant(entry["browse"], ua.VariantType.QualifiedName)
            elif item.AttributeId == ua.AttributeIds.DisplayName:
                dv.Value = ua.Variant(ua.LocalizedText(entry["display"]), ua.VariantType.LocalizedText)
            elif item.AttributeId == ua.AttributeIds.Description:
                dv.Value = ua.Variant(ua.LocalizedText(""), ua.VariantType.LocalizedText)
            elif item.AttributeId == ua.AttributeIds.DataType:
                dv.Value = ua.Variant(entry["data_type"], ua.VariantType.NodeId)
            elif item.AttributeId == ua.AttributeIds.ValueRank:
                dv.Value = ua.Variant(-1, ua.VariantType.Int32)
            elif item.AttributeId in (
                ua.AttributeIds.AccessLevel,
                ua.AttributeIds.UserAccessLevel,
            ):
                dv.Value = ua.Variant(3, ua.VariantType.Byte)
            elif item.AttributeId == ua.AttributeIds.Value:
                dv.Value = entry["value"]
            out.append(dv)
        return out

    async def browse(self, params: ua.BrowseParameters) -> list[ua.BrowseResult]:
        result = ua.BrowseResult()
        result.StatusCode = ua.StatusCode(ua.StatusCodes.Good)
        description = params.NodesToBrowse[0]
        for child_id, browse_name, node_class in self.children.get(
            description.NodeId.to_string(), []
        ):
            reference = ua.ReferenceDescription()
            reference.NodeId = ua.NodeId.from_string(child_id)
            prefix, _, plain = browse_name.partition(":")
            reference.BrowseName = (
                ua.QualifiedName(plain, int(prefix))
                if prefix.isdigit()
                else ua.QualifiedName(browse_name, 0)
            )
            reference.DisplayName = ua.LocalizedText(reference.BrowseName.Name)
            reference.NodeClass = node_class
            reference.ReferenceTypeId = ua.NodeId(ua.ObjectIds.Organizes)
            reference.IsForward = True
            result.References.append(reference)
        return [result]

    async def add_nodes(self, items: list[ua.AddNodesItem]) -> list[ua.AddNodesResult]:
        self.add_calls += 1
        self.add_items.extend(items)
        if self.add_error is not None:
            raise self.add_error
        result = ua.AddNodesResult()
        result.StatusCode = ua.StatusCode(self.add_status)
        if self.add_status == ua.StatusCodes.Good:
            item = items[0]
            added = (
                item.RequestedNewNodeId
                if not item.RequestedNewNodeId.has_null_identifier()
                else self.next_added
            )
            result.AddedNodeId = added
            attributes = item.NodeAttributes
            entry = {
                "class": item.NodeClass,
                "browse": item.BrowseName,
                "display": attributes.DisplayName.Text or item.BrowseName.Name,
                "data_type": ua.NodeId(11, 0),
                "value": ua.Variant(0.0, ua.VariantType.Double),
            }
            if isinstance(attributes, ua.VariableAttributes):
                entry["data_type"] = attributes.DataType
                entry["value"] = attributes.Value
            self.nodes[added.to_string()] = entry
            parent_key = item.ParentNodeId.to_string()
            self.children.setdefault(parent_key, []).append(
                (added.to_string(), f"{item.BrowseName.NamespaceIndex}:{item.BrowseName.Name}", item.NodeClass)
            )
        return [result]

    async def delete_nodes(self, params: ua.DeleteNodesParameters) -> list[ua.StatusCode]:
        self.delete_calls += 1
        self.delete_params.append(params)
        if self.delete_error is not None:
            raise self.delete_error
        status = ua.StatusCode(self.delete_status)
        if self.delete_status == ua.StatusCodes.Good and not self.keep_after_delete:
            for item in params.NodesToDelete:
                self.nodes.pop(item.NodeId.to_string(), None)
        return [status]


def _add_preview(**overrides) -> NodeAddPreview:
    values = {
        "parent_id": "ns=2;s=Line1",
        "browse_name": "2:NewNode",
        "node_class": "Object",
        "browse_namespace": 2,
        "requested_id": "ns=2;s=NewNode",
        "reference_type": node_management.REFERENCE_TYPE_OBJECT,
        "type_definition": node_management.TYPE_DEFINITION_OBJECT,
    }
    values.update(overrides)
    return NodeAddPreview(**values)


def _delete_preview(**overrides) -> NodeDeletePreview:
    values = {
        "node_id": "ns=2;s=Line1",
        "browse_name": "2:Line1",
        "node_class": "Object",
        "child_count": 0,
    }
    values.update(overrides)
    return NodeDeletePreview(**values)


# -- preview ---------------------------------------------------------------


async def test_an_object_preview_states_the_parent_reference_and_target() -> None:
    preview = await prepare_add_node(
        FakeNodeSession(),
        parent_id="ns=2;s=Line1",
        browse_name="NewNode",
        requested_id="ns=2;s=NewNode",
    )
    assert preview.can_send, preview.problem
    assert preview.node_class == "Object"
    assert preview.browse_namespace == 2
    assert preview.reference_type == node_management.REFERENCE_TYPE_OBJECT
    assert preview.type_definition == node_management.TYPE_DEFINITION_OBJECT
    assert "Organizes" in preview.describe()
    assert "ns=2;s=NewNode" in preview.describe()


async def test_a_variable_preview_types_the_scalar_value_from_its_datatype() -> None:
    preview = await prepare_add_node(
        FakeNodeSession(),
        parent_id="ns=2;s=Line1",
        browse_name="NewValve",
        node_class="Variable",
        requested_id="ns=2;s=NewValve",
        data_type_name="Double",
        value_text="3.25",
    )
    assert preview.can_send, preview.problem
    assert preview.data_type_name == "Double"
    assert preview.data_type_id == 11
    assert preview.qualified_browse_name() == "2:NewValve"
    assert "ns=2;s=NewValve" in preview.describe()
    assert "read/write" in preview.describe()
    unnamed = await prepare_add_node(
        FakeNodeSession(), parent_id="ns=2;s=Line1", browse_name="NewValve"
    )
    assert "explicit requested NodeId" in unnamed.problem
    bad = await prepare_add_node(
        FakeNodeSession(),
        parent_id="ns=2;s=Line1",
        browse_name="NewValve",
        node_class="Variable",
        requested_id="ns=2;s=NewValve",
        data_type_name="Double",
        value_text="not-a-number",
    )
    assert bad.problem.startswith("the initial value could not be typed")


async def test_a_duplicate_browse_name_or_unknown_parent_is_refused_before_sending() -> None:
    session = FakeNodeSession(child_ids=[("ns=2;s=Existing", "2:Existing", ua.NodeClass.Object)])
    duplicate = await prepare_add_node(
        session,
        parent_id="ns=2;s=Line1",
        browse_name="Existing",
        requested_id="ns=2;s=NewExisting",
    )
    assert "already has a child" in duplicate.problem
    missing = await prepare_add_node(
        session,
        parent_id="ns=2;s=Missing",
        browse_name="New",
        requested_id="ns=2;s=New",
    )
    assert "parent node could not be read" in missing.problem
    invalid = await prepare_add_node(session, parent_id="not-a-node", browse_name="New")
    assert invalid.problem


async def test_an_unsupported_class_or_datatype_is_refused_by_name() -> None:
    unsupported = await prepare_add_node(
        FakeNodeSession(),
        parent_id="ns=2;s=Line1",
        browse_name="Run",
        node_class="Method",
        requested_id="ns=2;s=Run",
    )
    assert "only an Object or a Variable" in unsupported.problem
    structure = await prepare_add_node(
        FakeNodeSession(),
        parent_id="ns=2;s=Line1",
        browse_name="Custom",
        node_class="Variable",
        requested_id="ns=2;s=Custom",
        data_type_name="Structure",
        value_text="1",
    )
    assert "built-in DataTypes only" in structure.problem


async def test_an_object_ignores_a_value_with_a_named_warning() -> None:
    preview = await prepare_add_node(
        FakeNodeSession(),
        parent_id="ns=2;s=Line1",
        browse_name="Obj",
        requested_id="ns=2;s=Obj",
        value_text="1.5",
    )
    assert preview.can_send
    assert any("fields are ignored" in warning for warning in preview.warnings)


async def test_a_delete_preview_counts_children_and_refuses_namespace_zero() -> None:
    session = FakeNodeSession(
        node_class=ua.NodeClass.Object,
        child_ids=[
            ("ns=2;s=Child1", "2:Child1", ua.NodeClass.Variable),
            ("ns=2;s=Child2", "2:Child2", ua.NodeClass.Variable),
        ],
    )
    preview = await prepare_delete_node(session, "ns=2;s=Line1")
    assert preview.can_send, preview.problem
    assert preview.child_count == 2
    assert "2 child node(s)" in preview.describe()
    assert any("not deleted" in warning for warning in preview.warnings)
    assert any("DeleteTargetReferences=true" in warning for warning in preview.warnings)
    standard = await prepare_delete_node(session, "i=85")
    assert "namespace 0" in standard.problem
    missing = await prepare_delete_node(session, "ns=2;s=Missing")
    assert "could not be read" in missing.problem


# -- send ------------------------------------------------------------------


async def test_add_sends_one_item_with_the_previewed_attributes_and_reads_it_back() -> None:
    session = FakeNodeSession()
    preview = await prepare_add_node(
        session,
        parent_id="ns=2;s=Line1",
        browse_name="NewValve",
        node_class="Variable",
        requested_id="ns=2;s=NewValve",
        data_type_name="Double",
        value_text="3.25",
    )
    result = await send_prepared_add(session, preview, authorization=AUTHORITY)
    assert result.outcome is NodeOutcome.CREATED, result.describe()
    assert session.add_calls == 1
    item = session.add_items[0]
    assert item.ParentNodeId.to_string() == "ns=2;s=Line1"
    assert item.RequestedNewNodeId.to_string() == "ns=2;s=NewValve"
    assert item.NodeClass == ua.NodeClass.Variable
    assert item.ReferenceTypeId.to_string() == "i=47"
    assert item.TypeDefinition.to_string() == "i=63"
    attributes = item.NodeAttributes
    assert isinstance(attributes, ua.VariableAttributes)
    assert attributes.DataType.to_string() == "i=11"
    assert attributes.Value.Value == 3.25
    assert attributes.AccessLevel == 3
    assert result.added_id == "ns=2;s=NewValve"
    assert "2:NewValve (Variable)" in result.read_back
    assert "3.25" in result.read_back
    assert result.authority == "test:unit (node management)"


async def test_a_timeout_on_add_is_outcome_unknown_and_never_retried() -> None:
    session = FakeNodeSession(add_error=TimeoutError())
    result = await send_prepared_add(session, _add_preview(), authorization=AUTHORITY)
    assert result.outcome is NodeOutcome.OUTCOME_UNKNOWN
    assert "may still have been added" in result.describe()
    assert session.add_calls == 1


async def test_a_refused_add_reports_the_server_status_or_service_fault() -> None:
    refused = await send_prepared_add(
        FakeNodeSession(add_status=ua.StatusCodes.BadNodeIdExists),
        _add_preview(),
        authorization=AUTHORITY,
    )
    assert refused.outcome is NodeOutcome.REFUSED
    assert refused.status == "BadNodeIdExists"
    faulted = await send_prepared_add(
        FakeNodeSession(add_error=UaStatusCodeError(ua.StatusCodes.BadUserAccessDenied)),
        _add_preview(),
        authorization=AUTHORITY,
    )
    assert faulted.outcome is NodeOutcome.REFUSED
    assert faulted.status == "BadUserAccessDenied"


async def test_an_unsendable_preview_raises_without_calling_the_session() -> None:
    session = FakeNodeSession()
    with pytest.raises(ValueError, match="cannot be added"):
        await send_prepared_add(
            session, _add_preview(problem="bad"), authorization=AUTHORITY
        )
    with pytest.raises(ValueError, match="cannot be deleted"):
        await send_prepared_delete(
            session, _delete_preview(problem="bad"), authorization=AUTHORITY
        )
    assert session.add_calls == 0 and session.delete_calls == 0


async def test_delete_sends_one_item_and_reports_the_read_back_status() -> None:
    session = FakeNodeSession()
    preview = await prepare_delete_node(session, "ns=2;s=Line1")
    result = await send_prepared_delete(session, preview, authorization=AUTHORITY)
    assert result.outcome is NodeOutcome.DELETED, result.describe()
    assert session.delete_calls == 1
    item = session.delete_params[0].NodesToDelete[0]
    assert item.NodeId.to_string() == "ns=2;s=Line1"
    assert item.DeleteTargetReferences is True
    assert "BadNodeIdUnknown" in result.read_back


async def test_delete_reports_a_still_readable_node_and_unknown_outcomes_honestly() -> None:
    still_there = await send_prepared_delete(
        FakeNodeSession(keep_after_delete=True),
        _delete_preview(),
        authorization=AUTHORITY,
    )
    assert still_there.outcome is NodeOutcome.DELETED
    assert "still reads" in still_there.read_back
    assert "evidence, not proof" in still_there.describe()
    timeout = await send_prepared_delete(
        FakeNodeSession(delete_error=TimeoutError()),
        _delete_preview(),
        authorization=AUTHORITY,
    )
    assert timeout.outcome is NodeOutcome.OUTCOME_UNKNOWN
    assert "may still have been deleted" in timeout.describe()
    faulted = await send_prepared_delete(
        FakeNodeSession(delete_error=UaStatusCodeError(ua.StatusCodes.BadUserAccessDenied)),
        _delete_preview(),
        authorization=AUTHORITY,
    )
    assert faulted.outcome is NodeOutcome.REFUSED
    assert faulted.status == "BadUserAccessDenied"
    refused = await send_prepared_delete(
        FakeNodeSession(delete_status=ua.StatusCodes.BadNodeIdUnknown),
        _delete_preview(),
        authorization=AUTHORITY,
    )
    assert refused.outcome is NodeOutcome.REFUSED
    assert refused.status == "BadNodeIdUnknown"
