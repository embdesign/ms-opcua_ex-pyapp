"""Several sessions in one window: create, switch, and never connect on a switch."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.sessions_page import SessionsPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus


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
    window._open_activity("sessions")
    qapp.processEvents()
    return runner, manager, window


def _close(qapp, runner, manager, window) -> None:
    window.shutdown()
    manager.shutdown()
    runner.stop()
    window.close()
    window.deleteLater()
    qapp.processEvents()


def test_a_new_session_is_created_active_and_unconnected(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        assert len(manager.sessions) == 1
        assert window.commands.key_map()["file.new_session"] == "Ctrl+N"

        assert window.run_command("file.new_session") is True
        assert len(manager.sessions) == 2
        assert manager.active is manager.sessions[1]
        assert not manager.active.is_connected
        assert "Nothing was connected" in window.status_label.text()

        page = window._open_activity("sessions")
        assert isinstance(page, SessionsPage)
        assert page.session_context is manager.sessions[1]
        assert page.info_label.text() == ""
    finally:
        _close(qapp, runner, manager, window)


def test_each_session_has_its_own_sessions_editor(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        first = manager.sessions[0]
        page_one = window._open_activity("sessions")
        assert isinstance(page_one, SessionsPage)
        assert page_one.session_context is first

        window.run_command("file.new_session")
        second = manager.active
        page_two = window._open_activity("sessions")
        assert isinstance(page_two, SessionsPage)
        assert page_two is not page_one
        assert page_two.session_context is second

        # Both editors stay in the grid, each bound to its own session.
        assert window.editor_grid.has_editor(f"session:{first.session_id}:sessions")
        assert window.editor_grid.has_editor(f"session:{second.session_id}:sessions")
        assert window.session_editor(first.session_id) is page_one
        assert window.session_editor(second.session_id) is page_two

        # Switching the active session opens that session's editor again, and the
        # other editor keeps the context it was created with.
        assert window.run_command("view.next_session") is True
        assert manager.active is first
        reopened = window._open_activity("sessions")
        assert reopened is page_one
        assert page_two.session_context is second

        assert len(manager.sessions) == 2
    finally:
        _close(qapp, runner, manager, window)
        assert manager.sessions == []


def test_one_session_alone_reports_that_there_is_nothing_to_switch(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        assert window.run_command("view.next_session") is True
        assert "Only one session" in window.status_label.text()
        assert len(manager.sessions) == 1
    finally:
        _close(qapp, runner, manager, window)


def test_each_session_has_its_own_pages_and_tool_editors(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        first = manager.active
        address_one = window._open_activity("address_space")
        window._on_monitor_requested("ns=2;s=Temperature")
        monitor_one = window.monitor_page
        assert monitor_one is not None

        window.run_command("file.new_session")
        second = manager.active
        address_two = window._open_activity("address_space")
        window._on_monitor_requested("ns=2;s=Speed")
        monitor_two = window.monitor_page
        assert monitor_two is not None

        # Two sessions, two page sets, two tool editors — never shared.
        assert address_one is not address_two
        assert monitor_one is not monitor_two
        assert monitor_one.node_ids() == ["ns=2;s=Temperature"]
        assert monitor_two.node_ids() == ["ns=2;s=Speed"]
        assert window.editor_grid.has_editor(f"session:{first.session_id}:address_space")
        assert window.editor_grid.has_editor(f"session:{second.session_id}:address_space")
        assert window.editor_grid.has_editor(window._tool_key("monitor"))

        # Switching back reaches the first session's pages again, unchanged.
        window.run_command("view.next_session")
        assert manager.active is first
        assert window._open_activity("address_space") is address_one
        assert window.monitor_page is monitor_one
        assert monitor_one.node_ids() == ["ns=2;s=Temperature"]
    finally:
        _close(qapp, runner, manager, window)
