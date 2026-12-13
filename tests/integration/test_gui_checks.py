"""The checks page: run, read the table and export a report."""

from __future__ import annotations

import json

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.checks_page import ChecksPage
from opcua_workbench.gui.pages.sessions_page import SessionsPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus
from opcua_workbench.models import PASSED

from .gui_support import (
    free_port,
    pump_until,
    start_demo_server_process,
    stop_demo_server_process,
)


def test_checks_run_and_export(qapp, tmp_path, monkeypatch) -> None:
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
        sessions.endpoint_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        sessions.connect_button.click()
        assert pump_until(qapp, lambda: manager.active is not None and manager.active.is_connected, 60)
        assert sessions.checks_button.isEnabled()

        sessions.checks_button.click()
        page = window.checks_page
        assert isinstance(page, ChecksPage)
        assert window.editor_grid.has_editor(window._tool_key("checks"))

        assert pump_until(qapp, lambda: page.model.rowCount() > 0, 30), page.status_label.text()
        results = page.results()
        assert len(results) == 6
        assert all(result.status == PASSED for result in results)
        assert "6 passed" in page.status_label.text()

        # The export writes the report it was given, through the worker executor.
        target = tmp_path / "report.json"
        monkeypatch.setattr(
            "opcua_workbench.gui.pages.checks_page.QFileDialog.getSaveFileName",
            lambda *args, **kwargs: (str(target), "JSON report (*.json)"),
        )
        page._on_export_json()
        assert pump_until(qapp, lambda: target.exists(), 30)
        document = json.loads(target.read_text(encoding="utf-8"))
        assert document["format"] == "opcua-workbench-check-report"
        assert document["summary"]["passed"] == 6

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
