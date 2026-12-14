"""Write & call page against the demo server: guard, preview, confirm, send once."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages import write_page
from opcua_workbench.gui.pages.sessions_page import SessionsPage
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


def test_previews_work_and_sends_are_refused_while_the_master_enable_is_off(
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
        settings = AppSettings()
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=settings,
            layouts=LayoutStore(tmp_path / "l.json"),
            log_bus=LogBus(),
        )
        sessions = window._open_activity("sessions")
        assert isinstance(sessions, SessionsPage)
        sessions.endpoint_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        sessions.connect_button.click()
        assert pump_until(qapp, lambda: manager.active is not None and manager.active.is_connected, 60)

        page = window._open_activity("write")
        assert isinstance(page, WritePage)
        # Off by default: the banner names the setting, the sends are disabled.
        assert page.master_enabled() is False
        assert page.guard_label.isVisible() or "Allow guarded operations" in page.guard_label.text()
        assert page.send_button.isEnabled() is False
        assert page.call_button.isEnabled() is False

        # A preview always works and sends nothing.
        page.node_edit.setText("ns=2;s=Setpoint")
        page.value_edit.setText("12.5")
        page.preview_button.click()
        assert pump_until(qapp, lambda: page.preview_state() is not None, 30)
        preview = page.preview_state()
        assert preview is not None and preview.can_send
        assert "12.5" in page.preview_label.text()

        # A programmatic send still refuses and says so.
        assert page.send() is False
        assert "guarded operations are off" in page.status_label.text().lower()

        # Turn the master enable on: the page follows the setting live.
        settings.guarded_operations_enabled = True
        page.refresh_master_enable()
        assert page.send_button.isEnabled() is True

        asked: list[str] = []
        monkeypatch.setattr(
            write_page, "ask_confirmation", lambda parent, title, text: (asked.append(text), True)[1]
        )
        assert page.send() is True
        assert pump_until(
            qapp, lambda: "written" in page.status_label.text().lower() or "failed" in page.status_label.text().lower(), 30
        ), page.status_label.text()
        assert asked and "cannot undo it" in asked[0]
        assert "read back 12.5" in page.result_view.toPlainText()

        sessions.disconnect_button.click()
        assert pump_until(qapp, lambda: not manager.active.is_connected, 30)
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
        sessions = window._open_activity("sessions")
        sessions.endpoint_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        sessions.connect_button.click()
        assert pump_until(qapp, lambda: manager.active is not None and manager.active.is_connected, 60)

        page = window._open_activity("write")
        page.node_edit.setText("ns=2;s=Setpoint")
        page.value_edit.setText("11")
        page.preview_button.click()
        assert pump_until(qapp, lambda: page.preview_state() is not None, 30)

        monkeypatch.setattr(write_page, "ask_confirmation", lambda *args, **kwargs: False)
        assert page.send() is False
        assert "not confirmed" in page.status_label.text()
        assert page.preview_state() is not None, "a declined write keeps its preview"

        sessions.disconnect_button.click()
        assert pump_until(qapp, lambda: not manager.active.is_connected, 30)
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

    page = WritePage(
        runner,
        manager,
        AppSettings(),
        tap_provider=lambda: FakeTap(),
    )
    try:
        assert page.master_enabled() is False
        assert page.send() is False
        assert page.call() is False
        assert rows and rows[0][0] == "guarded-operation" and rows[0][1] == "skipped"
        assert "guarded operations are off" in rows[0][2]
    finally:
        page.shutdown()
        page.deleteLater()
        manager.shutdown()
        runner.stop()
        qapp.processEvents()


def test_a_confirmed_method_call_is_sent_once_and_shows_its_output(qapp, tmp_path, monkeypatch) -> None:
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
        sessions = window._open_activity("sessions")
        sessions.endpoint_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        sessions.connect_button.click()
        assert pump_until(qapp, lambda: manager.active is not None and manager.active.is_connected, 60)

        page = window._open_activity("write")
        page.object_edit.setText("ns=2;s=Line1")
        page.method_edit.setText("ns=2;s=AddToSetpoint")

        # A wrong argument count is refused at the preview, before anything is sent.
        page.arguments_edit.setPlainText("")
        page.call_preview_button.click()
        assert pump_until(qapp, lambda: page.call_preview_state() is not None, 30)
        refused = page.call_preview_state()
        assert refused is not None and refused.can_send is False
        assert "takes 1 argument(s)" in refused.problem
        assert page.call() is False
        assert "cannot be sent" in page.status_label.text()

        page.arguments_edit.setPlainText("2.5")
        page.call_preview_button.click()
        assert pump_until(
            qapp,
            lambda: page.call_preview_state() is not None and page.call_preview_state().can_send,
            30,
        ), page.call_preview_label.text()
        monkeypatch.setattr(write_page, "ask_confirmation", lambda *args, **kwargs: True)
        assert page.call() is True
        assert pump_until(qapp, lambda: "called" in page.status_label.text().lower(), 30)
        # The demo method adds the argument to Setpoint (10.0) and returns the result.
        assert "outputs 12.5" in page.result_view.toPlainText()

        sessions.disconnect_button.click()
        assert pump_until(qapp, lambda: not manager.active.is_connected, 30)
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
