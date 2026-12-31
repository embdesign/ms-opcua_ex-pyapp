"""Explicit restore on the Write & call page against the demo server."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, ConnectionSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages import write_page
from opcua_workbench.gui.pages.write_page import WritePage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus

from .gui_support import (
    free_port,
    pump_until,
    start_demo_server_process,
    stop_demo_server_process,
)

SETPOINT = "ns=2;s=Setpoint"


def _connect(runner: AsyncRunner, manager: SessionManager, port: int) -> None:
    context = manager.active
    if context is None:
        context = manager.create_session()
    connection = runner.run_until_complete(
        context.service.connect(ConnectionSettings(endpoint_url=f"opc.tcp://127.0.0.1:{port}"))
    )
    context.set_connection(connection)
    assert context.is_connected


def _write_setpoint(page: WritePage, qapp, value: str) -> None:
    page.node_edit.setText(SETPOINT)
    page.value_edit.setText(value)
    page.preview_button.click()
    assert pump_until(qapp, lambda: page.preview_state() is not None, 30)
    assert page.send() is True
    assert pump_until(
        qapp,
        lambda: page.restore_candidate() is not None or "refused" in page.status_label.text(),
        30,
    ), page.status_label.text()


def test_a_confirmed_write_offers_the_previous_value_and_restores_it_after_confirmation(
    qapp, tmp_path, monkeypatch
) -> None:
    port = free_port()
    process = start_demo_server_process(port)
    runner = AsyncRunner()
    window = None
    manager = None
    try:
        runner.start()
        manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "t.json"))
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=AppSettings(guarded_operations_enabled=True),
            layouts=LayoutStore(tmp_path / "l.json"),
            log_bus=LogBus(),
        )
        window._open_activity("sessions")
        _connect(runner, manager, port)
        page = window._open_activity("write")
        assert isinstance(page, WritePage)
        assert page.restore_send_button.isEnabled() is False
        assert page.preview_restore() is False
        assert "No previous value" in page.status_label.text()

        asked: list[str] = []
        monkeypatch.setattr(
            write_page,
            "ask_confirmation",
            lambda parent, title, text: (asked.append(text), True)[1],
        )
        _write_setpoint(page, qapp, "12.5")
        candidate = page.restore_candidate()
        assert candidate is not None
        assert candidate[0] == SETPOINT
        assert candidate[1] == "10.0", "the value the node held before the write"
        assert "Previous value of ns=2;s=Setpoint: '10.0'" in page.restore_label.text()
        assert page.restore_send_button.isEnabled() is True

        assert page.preview_restore() is True
        assert pump_until(qapp, lambda: page.restore_preview_state() is not None, 30)
        restore = page.restore_preview_state()
        assert restore is not None and restore.can_send, restore
        assert restore.write.current_text == "12.5"
        assert "Restore ns=2;s=Setpoint to '10.0'" in page.restore_preview_label.text()

        assert page.restore() is True
        assert pump_until(qapp, lambda: page.restore_candidate() is None, 30)
        assert len(asked) == 2
        assert "Nothing is restored automatically" in asked[1]
        assert "cannot be undone" in asked[1]
        assert "read back 10.0" in page.result_view.toPlainText()
        assert page.restore_send_button.isEnabled() is False

        context = manager.active
        assert context is not None
        details = runner.run_until_complete(context.service.read_node_details(SETPOINT))
        assert float(details.value_text) == 10.0
        runner.run_until_complete(context.service.disconnect())
        context.set_connection(None)
    finally:
        if window is not None:
            window.shutdown()
        if manager is not None:
            manager.shutdown()
        runner.stop()
        if window is not None:
            window.close()
            window.deleteLater()
        qapp.processEvents()
        output = stop_demo_server_process(process)
        assert "Traceback" not in output, output


def test_a_declined_restore_sends_nothing_and_keeps_the_written_value(
    qapp, tmp_path, monkeypatch
) -> None:
    port = free_port()
    process = start_demo_server_process(port)
    runner = AsyncRunner()
    window = None
    manager = None
    try:
        runner.start()
        manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "t.json"))
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=AppSettings(guarded_operations_enabled=True),
            layouts=LayoutStore(tmp_path / "l.json"),
            log_bus=LogBus(),
        )
        window._open_activity("sessions")
        _connect(runner, manager, port)
        page = window._open_activity("write")
        monkeypatch.setattr(write_page, "ask_confirmation", lambda *args, **kwargs: True)
        _write_setpoint(page, qapp, "12.5")
        assert page.preview_restore() is True
        assert pump_until(qapp, lambda: page.restore_preview_state() is not None, 30)

        monkeypatch.setattr(write_page, "ask_confirmation", lambda *args, **kwargs: False)
        assert page.restore() is False
        assert "not confirmed" in page.status_label.text()
        assert page.restore_preview_state() is not None, "the preview stays available"
        context = manager.active
        assert context is not None
        details = runner.run_until_complete(context.service.read_node_details(SETPOINT))
        assert float(details.value_text) == 12.5
        runner.run_until_complete(context.service.disconnect())
        context.set_connection(None)
    finally:
        if window is not None:
            window.shutdown()
        if manager is not None:
            manager.shutdown()
        runner.stop()
        if window is not None:
            window.close()
            window.deleteLater()
        qapp.processEvents()
        output = stop_demo_server_process(process)
        assert "Traceback" not in output, output


def test_a_restore_refuses_while_the_master_enable_is_off_and_records_a_skipped_audit_row(
    qapp, tmp_path
) -> None:
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "t.json"))
    rows: list[tuple[str, str, str]] = []

    class FakeTap:
        def note_audit(self, operation: str, outcome: str, detail: str = "") -> bool:
            rows.append((operation, outcome, detail))
            return True

    page = WritePage(runner, manager, AppSettings(), tap_provider=lambda: FakeTap())
    try:
        assert page.restore() is False
        assert "guarded operations are off" in page.status_label.text().lower()
        assert rows and rows[0][0] == "guarded-operation"
        assert rows[0][1] == "skipped"
        assert "restore" in rows[0][2]
        assert page.restore_send_button.isEnabled() is False
    finally:
        page.shutdown()
        page.deleteLater()
        manager.shutdown()
        runner.stop()
        qapp.processEvents()
