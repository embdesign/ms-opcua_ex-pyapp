"""End-to-end GUI slice against a demo-server subprocess."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.address_space_page import AddressSpacePage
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


def _child_named(model, parent, name: str):
    for row in range(model.rowCount(parent)):
        index = model.index(row, 0, parent)
        if index.data() == name:
            return index
    return None


def test_connect_browse_inspect_and_disconnect_through_the_window(qapp, tmp_path) -> None:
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

        assert pump_until(qapp, lambda: manager.active is not None and manager.active.is_connected, 60), (
            sessions.status_label.text()
        )
        assert "anonymous" in sessions.status_label.text()

        address = window.page("address_space")
        assert isinstance(address, AddressSpacePage), "a successful connect opens the address space"
        assert pump_until(qapp, lambda: address.model.rowCount(address.model.index(0, 0)) > 0, 60), (
            address.status_label.text()
        )

        root = address.model.index(0, 0)
        line1 = _child_named(address.model, root, "Line1")
        assert line1 is not None, "Line1 is part of the demo model"
        address.view.expand(line1)
        assert pump_until(qapp, lambda: address.model.rowCount(line1) > 0, 60)

        temperature = _child_named(address.model, line1, "Temperature")
        assert temperature is not None
        address.view.setCurrentIndex(temperature)

        assert pump_until(
            qapp, lambda: window.inspector.title_label.text() == "Temperature", 60
        ), window.inspector.status_label.text()
        assert pump_until(qapp, lambda: window.inspector.value_view.toPlainText() == "21.5", 60)
        assert "Variable" in window.inspector.status_label.text()

        sessions.disconnect_button.click()
        assert pump_until(qapp, lambda: not manager.active.is_connected, 30)
        assert "Disconnected" in sessions.status_label.text()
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
