"""The Phase 1 vertical slice: connect → browse → inspect → read → disconnect.

Every operation goes through the composition root (``session.build_service``)
and the same service the GUI will use; nothing here builds a client directly.
"""

from __future__ import annotations

import pytest

from opcua_workbench import __version__
from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.errors import ConnectionFailedError, NotConnectedError
from opcua_workbench.session import build_service


async def test_discovery_lists_advertised_endpoints(demo_model) -> None:
    service = build_service()
    try:
        discovery = await service.discover(demo_model.endpoint)
    finally:
        await service.disconnect()

    assert discovery.endpoint_url == demo_model.endpoint
    assert discovery.endpoints, "the demo server must advertise at least one endpoint"
    endpoint = discovery.endpoints[0]
    assert endpoint.security_policy_label == "None"
    assert endpoint.security_mode == "None"
    assert "Anonymous" in endpoint.token_types
    assert discovery.server_application["application_name"] == "OPC UA Workbench Demo Server"
    assert discovery.server_application["application_uri"] == "urn:opcua-workbench:demo:server"


async def test_connect_reports_diagnostics(service, demo_model) -> None:
    info = service.connection
    assert info is not None
    assert info.endpoint_url == demo_model.endpoint
    assert info.security_policy_label == "None"
    assert info.auth_mode == "anonymous"
    assert info.manufacturer_name == "opcua-workbench"
    assert info.software_version == __version__
    uris = [entry.uri for entry in info.namespaces]
    assert "urn:opcua-workbench:demo" in uris
    assert "urn:opcua-workbench:demo:extra" in uris
    assert await service.connection_state() == "connected"


async def test_operations_require_a_session(tmp_path, demo_model) -> None:
    service = build_service(TrustStore(tmp_path / "trust.json"))
    with pytest.raises(NotConnectedError):
        await service.browse_children("i=85")
    with pytest.raises(NotConnectedError):
        await service.read_node_details("i=85")
    await service.disconnect()  # disconnecting an idle service is a no-op


async def test_connect_to_a_dead_port_fails_with_a_clear_message(tmp_path) -> None:
    service = build_service(TrustStore(tmp_path / "trust.json"))
    with pytest.raises(ConnectionFailedError) as excinfo:
        await service.connect(ConnectionSettings(endpoint_url="opc.tcp://127.0.0.1:1", connect_timeout=2.0))
    assert "127.0.0.1:1" in str(excinfo.value)
    assert not service.is_connected


async def test_browse_children_and_node_details(service, demo_model) -> None:
    children = await service.browse_children("i=85")
    by_name = {child.display_name: child for child in children}
    assert "Plant" in by_name
    plant = by_name["Plant"]
    assert plant.node_class == "Object"
    assert plant.node_id == demo_model.node_ids["plant"]
    assert plant.browse_name_namespace_index == 2  # qualified browse name from the demo model

    details = await service.read_node_details(demo_model.node_ids["temperature"])
    record = details.record
    assert record.node_class == "Variable"
    assert record.browse_name == "Temperature"
    assert record.namespace_uri == "urn:opcua-workbench:demo"
    assert record.data_type == "i=11"
    assert record.data_type_name == "Double"
    assert record.value_rank == -1
    assert "CurrentRead" in record.access_level_names
    assert record.type_definition_name == "BaseDataVariableType"

    attribute_names = [attribute.attribute for attribute in details.attributes]
    assert attribute_names[0] == "NodeId"
    assert "NamespaceUri" in attribute_names
    assert "DataTypeName" in attribute_names
    assert "TypeDefinition" in attribute_names

    directions = {(reference.direction, reference.reference_type_name) for reference in details.references}
    assert ("Forward", "HasTypeDefinition") in directions


async def test_read_value_returns_a_typed_snapshot(service, demo_model) -> None:
    snapshot = await service.read_value(demo_model.node_ids["temperature"])
    assert snapshot.status == "Good"
    assert snapshot.variant_type == "Double"
    assert isinstance(snapshot.value, float)


async def test_disconnect_releases_the_session(service, demo_model) -> None:
    assert service.is_connected
    await service.disconnect()
    assert not service.is_connected
    assert service.connection is None
    assert await service.connection_state() == "disconnected"
    with pytest.raises(NotConnectedError):
        await service.browse_children("i=85")
    # Reconnecting on the same service object works (the GUI reconnect flow).
    info = await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    assert info.endpoint_url == demo_model.endpoint
    children = await service.browse_children("i=85")
    assert children


async def test_namespaces_are_available_after_connect(service) -> None:
    uris = [entry.uri for entry in service.namespaces]
    assert "http://opcfoundation.org/UA/" in uris
    refreshed = await service.refresh_namespaces()
    assert [entry.uri for entry in refreshed] == uris
