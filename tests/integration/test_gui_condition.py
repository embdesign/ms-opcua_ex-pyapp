"""Condition-state read through the window."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.condition_page import ConditionPage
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


def test_condition_state_is_read_on_demand(qapp, tmp_path) -> None:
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

        window._on_condition_requested("ns=2;s=DemoAlarm")
        page = window.condition_page
        assert isinstance(page, ConditionPage)
        assert window.editor_grid.has_editor(window._tool_key("condition"))
        assert page.node_id() == "ns=2;s=DemoAlarm"

        assert pump_until(qapp, lambda: page.model.rowCount() > 0, 30), page.status_label.text()
        facts = dict(page.model.facts())
        assert facts == {
            "AckedState": False,
            "ConfirmedState": None,
            "EnabledState": True,
            "Retain": False,
        }
        assert page.state is not None
        assert page.state.browse_name == "DemoAlarm"
        assert "ConfirmedState is not exposed" in page.problems_label.text()

        # Refresh re-reads the same node and keeps the same facts.
        page.refresh_button.click()
        assert pump_until(qapp, lambda: "problem(s)" in page.status_label.text(), 30)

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
