"""Metadata writes against the demo server, through the one write path."""

from __future__ import annotations

from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.demo.demo_server import DEMO_PASSWORD, DEMO_USERNAME
from opcua_workbench.models import WriteAuthority, WriteOutcome
from opcua_workbench.opcua import WorkbenchService

AUTHORITY = WriteAuthority("test:integration", "metadata write")


async def _admin_service(service, demo_model):
    await service.connect(
        ConnectionSettings(
            endpoint_url=demo_model.endpoint,
            auth_mode="username",
            username=DEMO_USERNAME,
            password=DEMO_PASSWORD,
        )
    )
    return service


async def test_description_and_display_name_are_written_once_and_read_back(
    service, demo_model
) -> None:
    await _admin_service(service, demo_model)
    description = await service.metadata_write_preview(
        "ns=2;s=Line1", "Description", "New line description"
    )
    assert description.can_send, description.problem
    assert description.current_text == "Line1"
    result = await service.write_node_metadata(description, authorization=AUTHORITY)
    assert result.outcome is WriteOutcome.WRITTEN, result.describe()
    assert result.read_back_text == "New line description"
    assert result.matches is True
    details = await service.read_node_details("ns=2;s=Line1")
    assert details.description == "New line description"

    display = await service.metadata_write_preview(
        "ns=2;s=Line1", "DisplayName", "Line One"
    )
    assert display.can_send, display.problem
    assert display.current_text == "Line1"
    changed = await service.write_node_metadata(display, authorization=AUTHORITY)
    assert changed.outcome is WriteOutcome.WRITTEN, changed.describe()
    assert changed.matches is True
    assert (await service.read_node_details("ns=2;s=Line1")).display_name == "Line One"


async def test_browse_name_is_written_as_a_qualified_name_and_read_back(
    service, demo_model
) -> None:
    await _admin_service(service, demo_model)
    preview = await service.metadata_write_preview("ns=2;s=Line1", "BrowseName", "2:LineOne")
    assert preview.can_send, preview.problem
    assert preview.new_text == "2:LineOne"
    result = await service.write_node_metadata(preview, authorization=AUTHORITY)
    assert result.outcome is WriteOutcome.WRITTEN, result.describe()
    assert result.read_back_text == "2:LineOne"
    assert result.matches is True
    assert (await service.read_node_details("ns=2;s=Line1")).browse_name == "2:LineOne"


async def test_an_anonymous_user_cannot_write_metadata(demo_model, tmp_path) -> None:
    anonymous = WorkbenchService(trust_store=TrustStore(tmp_path / "trust-anon.json"))
    try:
        await anonymous.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
        preview = await anonymous.metadata_write_preview(
            "ns=2;s=Line1", "Description", "not allowed"
        )
        assert preview.can_send, preview.problem
        result = await anonymous.write_node_metadata(preview, authorization=AUTHORITY)
        assert result.outcome is WriteOutcome.REFUSED
        assert result.status == "BadUserAccessDenied"
        assert (await anonymous.read_node_details("ns=2;s=Line1")).description == "Line1"
    finally:
        await anonymous.shutdown()
