"""Project save/open through the window: intent only, and no device activity."""

from __future__ import annotations

import json

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.address_space_page import AddressSpacePage
from opcua_workbench.gui.pages.sessions_page import SessionsPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus

from .gui_support import pump_until


def _window(qapp, tmp_path) -> tuple[AsyncRunner, SessionManager, WorkbenchWindow]:
    runner = AsyncRunner()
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
    return runner, manager, window


def _close(qapp, runner, manager, window) -> None:
    window.shutdown()
    manager.shutdown()
    runner.stop()
    window.close()
    window.deleteLater()
    qapp.processEvents()


def test_a_project_round_trips_and_loading_connects_nothing(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        sessions = window._open_activity("sessions")
        address = window._open_activity("address_space")
        assert isinstance(sessions, SessionsPage)
        assert isinstance(address, AddressSpacePage)

        sessions.set_endpoint("opc.tcp://127.0.0.1:4840")
        assert address.set_start_node("ns=2;s=Line1")
        target = tmp_path / "project.json"

        window.save_project(target)
        assert pump_until(qapp, lambda: target.exists(), 20)
        assert pump_until(qapp, lambda: window.project_path == target, 20)

        # The document records intent only: no credentials, no geometry.
        document = json.loads(target.read_text(encoding="utf-8"))
        assert document["format"] == "opcua-workbench-project"
        assert document["version"] == 1
        assert "dock_state" not in document and "password" not in target.read_text()
        assert document["sessions"][0]["endpoint_url"] == "opc.tcp://127.0.0.1:4840"
        assert document["sessions"][0]["start_node_id"] == "ns=2;s=Line1"

        # Change both fields, then load the project: they come back, nothing connects.
        sessions.set_endpoint("opc.tcp://elsewhere:4840")
        assert address.set_start_node("i=85")
        window.open_project(target)
        assert pump_until(qapp, lambda: sessions.current_endpoint() == "opc.tcp://127.0.0.1:4840", 20)
        assert address.current_start_node() == "ns=2;s=Line1"
        assert manager.active is None or not manager.active.is_connected
        assert "Nothing was connected" in window.status_label.text()
    finally:
        _close(qapp, runner, manager, window)


def test_a_newer_project_is_refused_by_name(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        target = tmp_path / "newer.json"
        target.write_text(
            json.dumps({"format": "opcua-workbench-project", "version": 99, "sessions": []}),
            encoding="utf-8",
        )
        window.open_project(target)
        assert pump_until(qapp, lambda: "newer build" in window.status_label.text(), 20)

        # A project with no session is refused instead of half-applied.
        empty = tmp_path / "empty.json"
        empty.write_text(
            json.dumps({"format": "opcua-workbench-project", "version": 1, "sessions": []}),
            encoding="utf-8",
        )
        window.open_project(empty)
        assert pump_until(qapp, lambda: "contains no session" in window.status_label.text(), 20)
    finally:
        _close(qapp, runner, manager, window)


def test_the_file_menu_offers_the_project_commands(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        for command_id in ("file.open_project", "file.save_project", "file.save_project_as"):
            assert command_id in window.commands.ids()
            assert command_id in window._command_actions
    finally:
        _close(qapp, runner, manager, window)
