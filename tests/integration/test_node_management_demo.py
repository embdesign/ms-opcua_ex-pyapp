"""Node management against the demo server, through the one guarded path."""

from __future__ import annotations

from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.demo.demo_server import DEMO_PASSWORD, DEMO_USERNAME
from opcua_workbench.models import NodeOutcome, WriteAuthority
from opcua_workbench.opcua import WorkbenchService

AUTHORITY = WriteAuthority("test:integration", "node management")


def _admin_settings(endpoint: str) -> ConnectionSettings:
    return ConnectionSettings(
        endpoint_url=endpoint,
        auth_mode="username",
        username=DEMO_USERNAME,
        password=DEMO_PASSWORD,
    )


async def _admin_service(service, demo_model):
    connection = await service.connect(_admin_settings(demo_model.endpoint))
    assert connection.auth_mode == "username"
    return service


async def test_add_a_typed_variable_read_it_back_and_delete_it(service, demo_model) -> None:
    await _admin_service(service, demo_model)
    preview = await service.node_add_preview(
        parent_id="ns=2;s=Line1",
        browse_name="NewValve",
        node_class="Variable",
        requested_id="ns=2;s=NewValve",
        data_type_name="Double",
        value_text="3.25",
    )
    assert preview.can_send, preview.problem
    assert preview.data_type_name == "Double"
    result = await service.add_node(preview, authorization=AUTHORITY)
    assert result.outcome is NodeOutcome.CREATED, result.describe()
    assert result.added_id == "ns=2;s=NewValve"
    assert "2:NewValve (Variable)" in result.read_back
    assert "3.25" in result.read_back

    details = await service.read_node_details("ns=2;s=NewValve")
    assert details.node_class == "Variable"
    assert float(details.value_text) == 3.25

    duplicate = await service.node_add_preview(
        parent_id="ns=2;s=Line1",
        browse_name="NewValve",
        node_class="Variable",
        requested_id="ns=2;s=NewValve2",
        data_type_name="Double",
        value_text="1.0",
    )
    assert "already has a child" in duplicate.problem

    delete_preview = await service.node_delete_preview("ns=2;s=NewValve")
    assert delete_preview.can_send, delete_preview.problem
    assert delete_preview.child_count == 0
    deleted = await service.delete_node(delete_preview, authorization=AUTHORITY)
    assert deleted.outcome is NodeOutcome.DELETED, deleted.describe()
    assert "BadNodeIdUnknown" in deleted.read_back
    after = await service.read_node_details("ns=2;s=NewValve")
    assert after.status == "BadNodeIdUnknown"


async def test_an_existing_requested_node_id_is_refused_by_the_server(
    service, demo_model
) -> None:
    await _admin_service(service, demo_model)
    preview = await service.node_add_preview(
        parent_id="ns=2;s=Line1",
        browse_name="OtherName",
        node_class="Object",
        requested_id="ns=2;s=Setpoint",
    )
    assert preview.can_send, preview.problem
    result = await service.add_node(preview, authorization=AUTHORITY)
    assert result.outcome is NodeOutcome.REFUSED
    assert result.status == "BadNodeIdExists"


async def test_deleting_a_parent_leaves_its_child_in_place_and_says_so(
    service, demo_model
) -> None:
    await _admin_service(service, demo_model)
    parent = await service.node_add_preview(
        parent_id="ns=2;s=Line1",
        browse_name="Parent",
        node_class="Object",
        requested_id="ns=2;s=Parent",
    )
    assert parent.can_send, parent.problem
    added_parent = await service.add_node(parent, authorization=AUTHORITY)
    assert added_parent.outcome is NodeOutcome.CREATED, added_parent.describe()
    child = await service.node_add_preview(
        parent_id="ns=2;s=Parent",
        browse_name="Child",
        node_class="Variable",
        requested_id="ns=2;s=ParentChild",
        data_type_name="Int32",
        value_text="7",
    )
    assert child.can_send, child.problem
    added_child = await service.add_node(child, authorization=AUTHORITY)
    assert added_child.outcome is NodeOutcome.CREATED, added_child.describe()

    preview = await service.node_delete_preview("ns=2;s=Parent")
    assert preview.can_send, preview.problem
    assert preview.child_count == 1
    assert any("not deleted" in warning for warning in preview.warnings)
    deleted = await service.delete_node(preview, authorization=AUTHORITY)
    assert deleted.outcome is NodeOutcome.DELETED, deleted.describe()
    remaining = await service.read_node_details("ns=2;s=ParentChild")
    assert remaining.status == "Good", "asyncua's DeleteNodes does not cascade to children"


async def test_namespace_zero_delete_is_refused_before_sending(service, demo_model) -> None:
    await _admin_service(service, demo_model)
    preview = await service.node_delete_preview("i=85")
    assert not preview.can_send
    assert "namespace 0" in preview.problem


async def test_an_anonymous_user_is_refused_by_the_server(demo_model, tmp_path) -> None:
    anonymous = WorkbenchService(trust_store=TrustStore(tmp_path / "trust-anon.json"))
    try:
        await anonymous.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
        preview = await anonymous.node_add_preview(
            parent_id="ns=2;s=Line1",
            browse_name="AnonNode",
            node_class="Object",
            requested_id="ns=2;s=AnonNode",
        )
        assert preview.can_send, preview.problem
        result = await anonymous.add_node(preview, authorization=AUTHORITY)
        assert result.outcome is NodeOutcome.REFUSED
        assert result.status == "BadUserAccessDenied"
    finally:
        await anonymous.shutdown()
