"""Server status through the window."""

from __future__ import annotations

import json
from pathlib import Path

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.server_status_page import ServerStatusPage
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


def test_server_status_page_reads_and_exports(qapp, tmp_path) -> None:
    port = free_port()
    process = start_demo_server_process(port)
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
        assert not sessions.server_status_button.isEnabled()

        sessions.endpoint_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        sessions.connect_button.click()
        assert pump_until(qapp, lambda: manager.active is not None and manager.active.is_connected, 60)
        assert sessions.server_status_button.isEnabled()

        sessions.server_status_button.click()
        page = window.server_status_page
        assert isinstance(page, ServerStatusPage)
        assert window.editor_grid.has_editor(window._tool_key("server"))
        assert pump_until(qapp, lambda: page.snapshot is not None, 60), page.status_label.text()

        snapshot = page.snapshot
        assert snapshot is not None
        assert snapshot.state == "Running"
        assert page.state_label.text() == "Running"
        assert page.limits.rowCount() == 7
        assert "Server Running" in page.status_label.text()

        target = tmp_path / "status.json"
        page.export_to(target)
        assert pump_until(qapp, lambda: "Wrote" in page.status_label.text(), 30), page.status_label.text()
        payload = json.loads(Path(target).read_text(encoding="utf-8"))
        assert payload["format"] == "opcua-workbench-server-status"
        assert payload["status"]["state"] == "Running"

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
