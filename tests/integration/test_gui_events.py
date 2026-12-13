"""Live events through the window."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.events_page import EventsPage
from opcua_workbench.gui.pages.sessions_page import SessionsPage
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


def test_events_subscribe_stream_and_stop(qapp, tmp_path) -> None:
    port = free_port()
    process = start_demo_server_process(port, no_updates=False)
    runner = AsyncRunner()
    window = None
    manager = None
    try:
        runner.start()
        manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=AppSettings(),
            layouts=LayoutStore(tmp_path / "layouts.json"),
            log_bus=LogBus(),
        )
        window.show()
        qapp.processEvents()

        sessions = window._open_activity("sessions")
        assert isinstance(sessions, SessionsPage)
        sessions.endpoint_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        sessions.connect_button.click()
        assert pump_until(qapp, lambda: manager.active is not None and manager.active.is_connected, 60)
        assert sessions.events_button.isEnabled()

        sessions.events_button.click()
        page = window.events_page
        assert isinstance(page, EventsPage)
        assert window.editor_grid.has_editor(window._tool_key("events"))
        assert page.source_node_id() == "i=2253"

        page.start()
        assert pump_until(qapp, lambda: page.model.rowCount() > 0, 30), page.status_label.text()
        assert page.is_listening
        record = page.model.records()[0]
        assert record.message.startswith("Demo event")
        assert "Listening for events" in page.status_label.text()

        # The selected event's complete field list stays readable.
        page.view.selectRow(0)
        details = page.details_view.toPlainText()
        assert "Message:" in details and "Severity:" in details

        page.stop()
        assert pump_until(qapp, lambda: not page.is_listening, 30)
        assert "Event subscription stopped" in page.status_label.text()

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
