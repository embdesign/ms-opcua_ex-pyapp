"""Node management page against the demo server: guard, preview, confirm, send once."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, ConnectionSettings, TrustStore
from opcua_workbench.demo.demo_server import DEMO_PASSWORD, DEMO_USERNAME
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages import node_page
from opcua_workbench.gui.pages.node_page import NodePage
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
    settings = ConnectionSettings(
        endpoint_url=f"opc.tcp://127.0.0.1:{port}",
        auth_mode="username",
        username=DEMO_USERNAME,
        password=DEMO_PASSWORD,
    )
    connection = runner.run_until_complete(context.service.connect(settings))
    context.set_connection(connection)
    assert context.is_connected


def test_previews_work_and_sends_are_refused_while_the_master_enable_is_off(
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

        page = window._open_activity("nodes")
        assert isinstance(page, NodePage)
        assert page.master_enabled() is False
        assert "Allow guarded operations" in page.guard_label.text()
        assert page.add_button.isEnabled() is False
        assert page.delete_button.isEnabled() is False

        page.parent_edit.setText("ns=2;s=Line1")
        page.browse_edit.setText("GuiGuard")
        page.requested_edit.setText("ns=2;s=GuiGuard")
        page.add_preview_button.click()
        assert pump_until(qapp, lambda: page.add_preview_state() is not None, 30)
        preview = page.add_preview_state()
        assert preview is not None and preview.can_send
        assert "ns=2;s=GuiGuard" in page.add_preview_label.text()

        assert page.add() is False
        assert "guarded operations are off" in page.status_label.text().lower()
        context = manager.active
        assert context is not None
        details = runner.run_until_complete(
            context.service.read_node_details("ns=2;s=GuiGuard")
        )
        assert details.status == "BadNodeIdUnknown"

        settings.guarded_operations_enabled = True
        page.refresh_master_enable()
        assert page.add_button.isEnabled() is True
        assert page.delete_button.isEnabled() is True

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


def test_a_confirmed_add_and_delete_are_sent_once_and_read_back(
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

        page = window._open_activity("nodes")
        assert isinstance(page, NodePage)
        page.parent_edit.setText("ns=2;s=Line1")
        page.browse_edit.setText("GuiNode")
        page.class_combo.setCurrentText("Variable")
        page.requested_edit.setText("ns=2;s=GuiNode")
        page.data_type_combo.setCurrentText("Double")
        page.value_edit.setText("2.5")
        page.add_preview_button.click()
        assert pump_until(qapp, lambda: page.add_preview_state() is not None, 30)
        preview = page.add_preview_state()
        assert preview is not None and preview.can_send, preview
        assert "Double" in page.add_preview_label.text()

        asked: list[str] = []
        monkeypatch.setattr(
            node_page, "ask_confirmation", lambda parent, title, text: (asked.append(text), True)[1]
        )
        assert page.add() is True
        assert pump_until(
            qapp,
            lambda: "added" in page.status_label.text().lower()
            or "failed" in page.status_label.text().lower(),
            30,
        ), page.status_label.text()
        assert asked and "Add the Variable" in asked[0]
        assert "cannot undo it" in asked[0]
        assert "server returned ns=2;s=GuiNode" in page.result_view.toPlainText()
        assert "2:GuiNode (Variable)" in page.result_view.toPlainText()

        context = manager.active
        assert context is not None
        details = runner.run_until_complete(
            context.service.read_node_details("ns=2;s=GuiNode")
        )
        assert details.node_class == "Variable"
        assert float(details.value_text) == 2.5

        page.node_edit.setText("ns=2;s=GuiNode")
        page.delete_preview_button.click()
        assert pump_until(qapp, lambda: page.delete_preview_state() is not None, 30)
        delete_preview = page.delete_preview_state()
        assert delete_preview is not None and delete_preview.can_send
        assert "no child nodes" in page.delete_preview_label.text()
        asked.clear()
        assert page.delete() is True
        assert pump_until(
            qapp,
            lambda: "deleted" in page.status_label.text().lower()
            or "failed" in page.status_label.text().lower(),
            30,
        ), page.status_label.text()
        assert asked and "cannot be undone" in asked[0]
        assert "BadNodeIdUnknown" in page.result_view.toPlainText()
        after = runner.run_until_complete(
            context.service.read_node_details("ns=2;s=GuiNode")
        )
        assert after.status == "BadNodeIdUnknown"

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


def test_a_declined_confirmation_sends_nothing(qapp, tmp_path, monkeypatch) -> None:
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
        page = window._open_activity("nodes")
        page.parent_edit.setText("ns=2;s=Line1")
        page.browse_edit.setText("Declined")
        page.requested_edit.setText("ns=2;s=Declined")
        page.add_preview_button.click()
        assert pump_until(qapp, lambda: page.add_preview_state() is not None, 30)

        monkeypatch.setattr(node_page, "ask_confirmation", lambda *args, **kwargs: False)
        assert page.add() is False
        assert "not confirmed" in page.status_label.text()
        assert page.add_preview_state() is not None, "a declined add keeps its preview"
        context = manager.active
        assert context is not None
        details = runner.run_until_complete(
            context.service.read_node_details("ns=2;s=Declined")
        )
        assert details.status == "BadNodeIdUnknown"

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

    page = NodePage(
        runner,
        manager,
        AppSettings(),
        tap_provider=lambda: FakeTap(),
    )
    try:
        assert page.master_enabled() is False
        assert page.add() is False
        assert page.delete() is False
        assert len(rows) == 2
        assert rows[0][0] == "guarded-operation" and rows[0][1] == "skipped"
        assert "node add" in rows[0][2]
        assert "node delete" in rows[1][2]
    finally:
        page.shutdown()
        page.deleteLater()
        manager.shutdown()
        runner.stop()
        qapp.processEvents()
