"""History read through the window."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.history_page import HistoryPage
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


def test_history_reads_the_window_and_names_the_outcome(qapp, tmp_path) -> None:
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

        window._on_history_requested("ns=2;s=HistoryValue")
        page = window.history_page
        assert isinstance(page, HistoryPage)
        assert window.editor_grid.has_editor(window._tool_key("history"))
        assert page.node_id() == "ns=2;s=HistoryValue"

        assert pump_until(qapp, lambda: page.model.rowCount() > 0, 30), page.status_label.text()
        values = [sample.value_text for sample in page.model.samples()]
        assert values == ["3.0", "2.0", "1.0"]
        assert "3 value(s) read (Good)" in page.status_label.text()
        assert page.result is not None
        assert page.result.node_id == "ns=2;s=HistoryValue"

        # The chart is a view of the same values, never a second query.
        series = page.chart.series()
        assert series.node_id == "ns=2;s=HistoryValue"
        assert series.count() == 3
        assert series.minimum() == 1.0 and series.maximum() == 3.0

        # Refresh re-reads the same node and keeps the same values.
        page.refresh_button.click()
        assert pump_until(qapp, lambda: page.model.rowCount() == 3, 30)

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
