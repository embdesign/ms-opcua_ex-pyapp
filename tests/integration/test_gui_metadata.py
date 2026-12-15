"""Metadata writes on the Write & call page against the demo server."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, ConnectionSettings, TrustStore
from opcua_workbench.demo.demo_server import DEMO_PASSWORD, DEMO_USERNAME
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


def _connect_admin(runner: AsyncRunner, manager: SessionManager, port: int) -> None:
    context = manager.active
    if context is None:
        context = manager.create_session()
    connection = runner.run_until_complete(
        context.service.connect(
            ConnectionSettings(
                endpoint_url=f"opc.tcp://127.0.0.1:{port}",
                auth_mode="username",
                username=DEMO_USERNAME,
                password=DEMO_PASSWORD,
            )
        )
    )
    context.set_connection(connection)
    assert context.is_connected


def test_a_confirmed_metadata_write_is_previewed_sent_once_and_read_back(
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
        _connect_admin(runner, manager, port)

        page = window._open_activity("write")
        assert isinstance(page, WritePage)
        page.metadata_node_edit.setText("ns=2;s=Line1")
        page.metadata_attribute_combo.setCurrentText("Description")
        page.metadata_value_edit.setText("Gui description")
        page.metadata_preview_button.click()
        assert pump_until(qapp, lambda: page.metadata_preview_state() is not None, 30)
        preview = page.metadata_preview_state()
        assert preview is not None and preview.can_send, preview
        assert "Gui description" in page.metadata_preview_label.text()
        assert "Line1" in page.metadata_preview_label.text()

        asked: list[str] = []
        monkeypatch.setattr(
            write_page,
            "ask_confirmation",
            lambda parent, title, text: (asked.append(text), True)[1],
        )
        assert page.write_metadata() is True
        assert pump_until(
            qapp,
            lambda: "written" in page.status_label.text().lower()
            or "failed" in page.status_label.text().lower(),
            30,
        ), page.status_label.text()
        assert asked and "Description" in asked[0]
        assert "cannot undo it" in asked[0]
        assert "read back 'Gui description'" in page.result_view.toPlainText()

        context = manager.active
        assert context is not None
        details = runner.run_until_complete(
            context.service.read_node_details("ns=2;s=Line1")
        )
        assert details.description == "Gui description"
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


def test_metadata_preview_works_while_the_master_enable_is_off_and_a_send_refuses(
    qapp, tmp_path
) -> None:
    port = free_port()
    process = start_demo_server_process(port)
    runner = AsyncRunner()
    window = None
    manager = None
    try:
        runner.start()
        manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "t.json"))
        settings = AppSettings()
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=settings,
            layouts=LayoutStore(tmp_path / "l.json"),
            log_bus=LogBus(),
        )
        window._open_activity("sessions")
        _connect_admin(runner, manager, port)
        page = window._open_activity("write")
        assert page.metadata_write_button.isEnabled() is False
        page.metadata_node_edit.setText("ns=2;s=Line1")
        page.metadata_attribute_combo.setCurrentText("Description")
        page.metadata_value_edit.setText("Not allowed")
        page.metadata_preview_button.click()
        assert pump_until(qapp, lambda: page.metadata_preview_state() is not None, 30)
        preview = page.metadata_preview_state()
        assert preview is not None and preview.can_send

        assert page.write_metadata() is False
        assert "guarded operations are off" in page.status_label.text().lower()
        context = manager.active
        assert context is not None
        details = runner.run_until_complete(
            context.service.read_node_details("ns=2;s=Line1")
        )
        assert details.description == "Line1"

        settings.guarded_operations_enabled = True
        page.refresh_master_enable()
        assert page.metadata_write_button.isEnabled() is True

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


def test_a_declined_metadata_write_sends_nothing(qapp, tmp_path, monkeypatch) -> None:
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
        _connect_admin(runner, manager, port)
        page = window._open_activity("write")
        page.metadata_node_edit.setText("ns=2;s=Line1")
        page.metadata_attribute_combo.setCurrentText("DisplayName")
        page.metadata_value_edit.setText("Declined")
        page.metadata_preview_button.click()
        assert pump_until(qapp, lambda: page.metadata_preview_state() is not None, 30)
        monkeypatch.setattr(write_page, "ask_confirmation", lambda *args, **kwargs: False)
        assert page.write_metadata() is False
        assert "not confirmed" in page.status_label.text()
        assert page.metadata_preview_state() is not None
        context = manager.active
        assert context is not None
        details = runner.run_until_complete(
            context.service.read_node_details("ns=2;s=Line1")
        )
        assert details.display_name == "Line1"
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


def test_the_guard_refusal_is_recorded_as_a_skipped_audit_row(qapp, tmp_path) -> None:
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
        assert page.write_metadata() is False
        assert rows and rows[0][0] == "guarded-operation"
        assert rows[0][1] == "skipped"
        assert "metadata write" in rows[0][2]
    finally:
        page.shutdown()
        page.deleteLater()
        manager.shutdown()
        runner.stop()
        qapp.processEvents()
