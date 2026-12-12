"""Multi-session behaviour: independent workspaces, navigation, and teardown.

One window hosts several :class:`SessionWorkspace` pages — the operator watches
two servers, or the same server twice, side by side. These tests pin the
contract that makes that safe: sessions never share a client or a selection,
closing one releases only its own client, and the keyboard paths reach every
session without touching a window-level page.
"""

from __future__ import annotations

import asyncio
import contextlib
import time

import pytest

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.main_window import MainWindow
from opcua_workbench.opcua.client_service import OpcUaService

pytestmark = pytest.mark.integration


def _make_multi_window(qapp, tmp_path):
    """A window over one runner whose sessions are all test-owned services."""
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    window._wb_runner = runner
    return window


def _close_multi_window(window) -> None:
    window.shutdown()
    runner = window._wb_runner
    for service in list(window.services):
        with contextlib.suppress(Exception):  # best effort on teardown
            runner.run_until_complete(service.shutdown, timeout=3.0)
    runner.stop()
    window.close()
    window.deleteLater()


def test_two_sessions_are_independent(qapp, tmp_path) -> None:
    """Each workspace owns its service, pages and selection — never a shared one."""
    window = _make_multi_window(qapp, tmp_path)
    try:
        first = window.workspaces[0]
        second = window.add_session()

        assert first is not second
        assert first.service is not second.service
        assert first.browser_page is not second.browser_page
        assert window.active_workspace is second  # the newest session is active

        # The selection is local: "use browser selection" reads its own tree.
        first.browser_page._current_node_id = "ns=2;s=First"
        second.browser_page._current_node_id = "ns=2;s=Second"

        second.tests_page._on_use_selection()
        assert second.tests_page.variable_edit.text() == "ns=2;s=Second"
        second.export_page._on_use_selection()
        assert second.export_page.subtree_edit.text() == "ns=2;s=Second"

        first.tests_page._on_use_selection()
        assert first.tests_page.variable_edit.text() == "ns=2;s=First"
    finally:
        _close_multi_window(window)


def test_adding_a_session_opens_no_socket(qapp, tmp_path, monkeypatch) -> None:
    """Building a session performs no device activity: no connect, no send."""
    import opcua_workbench.opcua.client_service as client_service_module
    import opcua_workbench.opcua.session_setup as session_setup

    def _fail(*_args, **_kwargs):  # pragma: no cover - must never run
        raise AssertionError("adding a session must not build an asyncua client")

    monkeypatch.setattr(session_setup, "Client", _fail)
    monkeypatch.setattr(client_service_module, "Client", _fail)
    window = _make_multi_window(qapp, tmp_path)
    try:
        second = window.add_session()
        third = window.add_session()
        assert len(window.workspaces) == 3
        assert not second.service.is_connected
        assert not third.service.is_connected
    finally:
        _close_multi_window(window)


def test_closing_the_last_session_reopens_one(qapp, tmp_path) -> None:
    """The window always hosts at least one session; closing releases only its own."""
    window = _make_multi_window(qapp, tmp_path)
    try:
        first = window.workspaces[0]
        second = window.add_session()
        second_service = second.service

        window.close_session(second)
        assert window.workspaces == [first]
        assert window.active_workspace is first
        assert second_service not in window.services

        window.close_session(first)
        # The window never ends up session-less: a fresh one takes its place.
        assert len(window.workspaces) == 1
        replacement = window.workspaces[0]
        assert replacement is not first
        assert replacement.service is not first.service
    finally:
        _close_multi_window(window)


def test_closing_a_session_cancels_browser_reads(qapp, tmp_path) -> None:
    """A browse still in flight must not outlive its session."""
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    try:
        workspace = window.workspaces[0]
        page = workspace.browser_page

        async def slow_browse() -> list[object]:
            await asyncio.sleep(30.0)
            return []

        page._submit(slow_browse, on_done=lambda _children: None, on_error=lambda _message: None)
        assert len(page._tasks) == 1
        key = next(iter(page._tasks))

        deadline = time.monotonic() + 5.0
        while not runner.is_active(key) and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        assert runner.is_active(key), "the browse did not start"

        window.close_session(workspace)

        assert page._tasks == {}
        deadline = time.monotonic() + 5.0
        while runner.is_active(key) and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        assert not runner.is_active(key), "the browse kept running after its session was closed"
    finally:
        window.shutdown()
        for session_service in window.services:
            runner.run_until_complete(session_service.shutdown, timeout=3.0)
        runner.stop()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_unified_monitor_follows_sessions(qapp, tmp_path) -> None:
    """Every session's monitor is aggregated while open and dropped when closed."""
    window = _make_multi_window(qapp, tmp_path)
    try:
        first = window.workspaces[0]
        second = window.add_session()
        assert window.unified_monitor_page._sessions.keys() == {first, second}

        window.close_session(second)
        assert window.unified_monitor_page._sessions.keys() == {first}
    finally:
        _close_multi_window(window)


def test_view_menu_offers_page_and_session_navigation(qapp, tmp_path, monkeypatch) -> None:
    """Thirteen pages across N sessions need a keyboard path, not only the activity bar."""
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = _make_multi_window(qapp, tmp_path)
    try:
        workspace = window.workspaces[0]
        assert window.next_page_action.shortcut().toString() == "Ctrl+PgDown"
        assert window.previous_page_action.shortcut().toString() == "Ctrl+PgUp"
        assert window.next_session_action.shortcut().toString() == "Ctrl+Tab"
        assert window.previous_session_action.shortcut().toString() == "Ctrl+Shift+Tab"

        workspace.show_page("connection")
        window.next_page_action.trigger()
        assert workspace.current_page_id() == "server"
        window.previous_page_action.trigger()
        assert workspace.current_page_id() == "connection"
        # Wraps around instead of stopping at the ends. The last session page is
        # now Recording, so backing up from Connection lands there.
        window.previous_page_action.trigger()
        assert workspace.current_page_id() == "recording"
        window.next_page_action.trigger()
        assert workspace.current_page_id() == "connection"

        second = window.add_session()
        window._activate_workspace(workspace)
        window.next_session_action.trigger()
        assert window.active_workspace is second
        window.previous_session_action.trigger()
        assert window.active_workspace is workspace

        # From a window-level page the pair continues at the first/last session.
        window._show_page("logs")
        window.next_session_action.trigger()
        assert window.active_workspace is workspace
        window._show_page("logs")
        window.previous_session_action.trigger()
        assert window.active_workspace is second
    finally:
        _close_multi_window(window)


def test_show_tab_reaches_a_non_active_session(qapp, tmp_path) -> None:
    """A cross-page jump activates the session that owns the page."""
    window = _make_multi_window(qapp, tmp_path)
    try:
        first = window.workspaces[0]
        second = window.add_session()
        assert window.active_workspace is second

        # Jumping to the *first* session's history page activates that session.
        window.show_tab(first.history_page)
        assert window.active_workspace is first
        assert window.current_page_id() == "history"

        # A window-level page is reachable the same way.
        window.show_tab(window.logs_page)
        assert window.current_page_id() == "logs"
    finally:
        _close_multi_window(window)


def test_inspector_follows_the_active_session_only(qapp, tmp_path) -> None:
    """One dock, one session: a background session's selection must not move it."""
    window = _make_multi_window(qapp, tmp_path)
    try:
        first = window.workspaces[0]
        second = window.add_session()
        assert window.inspector_dock.panel._service is second.service

        # The background session selecting a node leaves the dock alone…
        first.browser_page.selection_changed.emit("ns=2;s=Background")
        assert window.inspector_dock.panel.node_edit.text() != "ns=2;s=Background"

        # …while the active session's selection feeds it.
        second.browser_page.selection_changed.emit("ns=2;s=Active")
        assert window.inspector_dock.panel.node_edit.text() == "ns=2;s=Active"

        # Switching sessions re-points the dock at the new session's service.
        window._activate_workspace(first)
        assert window.inspector_dock.panel._service is first.service
    finally:
        _close_multi_window(window)
