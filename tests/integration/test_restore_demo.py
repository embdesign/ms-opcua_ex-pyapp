"""Explicit restore against the demo server: one more confirmed write, never automatic."""

from __future__ import annotations

from opcua_workbench.config import ConnectionSettings
from opcua_workbench.models import WriteAuthority, WriteOutcome

AUTHORITY = WriteAuthority("test:integration", "restore")


async def test_a_write_then_an_explicit_restore_puts_the_previous_value_back(
    service, demo_model
) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    before = await service.read_node_details("ns=2;s=Setpoint")
    assert float(before.value_text) == 10.0

    preview = await service.write_preview("ns=2;s=Setpoint", "12.5")
    assert preview.can_send, preview.problem
    assert preview.restorable_text == "10.0"
    written = await service.write_node_value(preview, authorization=AUTHORITY)
    assert written.outcome is WriteOutcome.WRITTEN, written.describe()
    assert float((await service.read_node_details("ns=2;s=Setpoint")).value_text) == 12.5

    restore = await service.restore_preview(
        preview.node_id, preview.restorable_text, previous_source="2026-12-31T10:00:00Z"
    )
    assert restore.can_send, restore.problem
    assert restore.write.current_text == "12.5"
    assert "Restore ns=2;s=Setpoint to '10.0'" in restore.describe()
    result = await service.restore_node_value(restore, authorization=AUTHORITY)
    assert result.outcome is WriteOutcome.WRITTEN, result.describe()
    assert result.read_back_text == "10.0"
    after = await service.read_node_details("ns=2;s=Setpoint")
    assert float(after.value_text) == 10.0


async def test_a_restore_of_a_value_that_no_longer_types_is_refused_before_sending(
    service, demo_model
) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    restore = await service.restore_preview("ns=2;s=Setpoint", "not a number")
    assert not restore.can_send
    assert "needs a number" in restore.problem
    assert float((await service.read_node_details("ns=2;s=Setpoint")).value_text) == 10.0


async def test_a_restore_is_refused_by_the_server_when_the_node_is_read_only(
    service, demo_model
) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    restore = await service.restore_preview("ns=2;s=Samples", "[1.0, 2.0, 3.0]")
    assert restore.can_send, restore.problem
    assert restore.write.typed_name == "Double[]"
    result = await service.restore_node_value(restore, authorization=AUTHORITY)
    assert result.outcome is WriteOutcome.REFUSED
    assert result.status == "BadUserAccessDenied"
    assert result.read_back_text is None
