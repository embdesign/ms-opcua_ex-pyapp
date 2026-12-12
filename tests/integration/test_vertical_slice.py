"""The Phase 1 vertical slice at service level: connect → browse → inspect → disconnect."""

from __future__ import annotations

import pytest

from opcua_workbench.config import ConnectionSettings
from opcua_workbench.errors import ConnectionFailedError, InvalidNodeIdError


async def _connect(service, model):
    return await service.connect(ConnectionSettings(endpoint_url=model.endpoint))


async def test_connect_browse_inspect_disconnect(service, demo_model) -> None:
    connection = await _connect(service, demo_model)
    assert connection.endpoint_url == demo_model.endpoint
    assert connection.security_policy_label == "None"
    assert connection.auth_mode == "anonymous"

    root_children = await service.browse_children("i=85")
    names = {child.display_name for child in root_children}
    assert {"Line1", "DeviceConfig"} <= names
    line1 = next(child for child in root_children if child.display_name == "Line1")
    assert line1.node_class == "Object"

    line_children = await service.browse_children(line1.node_id)
    by_name = {child.display_name: child for child in line_children}
    assert {"Temperature", "Speed", "Pressure", "Samples"} <= set(by_name)

    details = await service.read_node_details(by_name["Temperature"].node_id)
    assert details.display_name == "Temperature"
    assert details.node_class == "Variable"
    assert details.browse_name == "Temperature"
    assert details.value_rank.startswith("-1 (scalar")
    assert details.value_text == "21.5"
    assert details.status == "Good"

    array_details = await service.read_node_details(by_name["Samples"].node_id)
    assert array_details.value_rank.startswith("0 (one or more dimensions")
    assert "3.0" in array_details.value_text

    await service.disconnect()
    assert not service.is_connected
    with pytest.raises(ConnectionFailedError, match="No session is open"):
        await service.browse_children("i=85")


async def test_invalid_node_ids_are_refused_before_a_request(service, demo_model) -> None:
    await _connect(service, demo_model)
    with pytest.raises(InvalidNodeIdError, match="Expected forms"):
        await service.read_node_details("not-a-node-id")
    await service.disconnect()


async def test_a_secure_endpoint_is_refused_without_approval(service, demo_model) -> None:
    """No silent downgrade: the demo advertises only None, so a secure request fails."""
    settings = ConnectionSettings(
        endpoint_url=demo_model.endpoint,
        security_policy_uri="http://opcfoundation.org/UA/SecurityPolicy#Basic256Sha256",
        security_mode="SignAndEncrypt",
        server_certificate_der=b"not-a-certificate",
        client_certificate_path="/nonexistent/cert.pem",
        client_private_key_path="/nonexistent/key.pem",
    )
    with pytest.raises(Exception) as excinfo:
        await service.connect(settings)
    assert "does not advertise" in str(excinfo.value) or "certificate" in str(excinfo.value).lower()
    assert not service.is_connected
