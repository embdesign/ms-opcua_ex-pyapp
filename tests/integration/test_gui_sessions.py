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


def test_switching_sessions_follows_the_active_one(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        window.run_command("file.new_session")
        page = window._open_activity("sessions")
        assert isinstance(page, SessionsPage)
        second = manager.active
        assert page.session_context is second

        assert window.run_command("view.next_session") is True
        assert manager.active is manager.sessions[0]
        assert page.session_context is manager.sessions[0]
        assert "Nothing was connected by the switch" in window.status_label.text()

        assert window.run_command("view.previous_session") is True
        assert manager.active is second
        assert page.session_context is second

        # Both sessions are released through the normal shutdown path.
        assert len(window._manager.sessions) == 2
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
