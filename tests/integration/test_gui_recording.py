"""Recording through the window: start, capture monitor values, stop, read the file."""

from __future__ import annotations

import sqlite3

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.recording_page import RecordingPage
from opcua_workbench.gui.pages.sessions_page import SessionsPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus
from opcua_workbench.recording import FORMAT, check_document, connect

from .gui_support import (
    free_port,
    pump_until,
    start_demo_server_process,
    stop_demo_server_process,
)


def _rows(path, table: str) -> int:
    connection = sqlite3.connect(path)
    try:
        return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        connection.close()


def test_a_recording_captures_monitor_values_and_stops_cleanly(qapp, tmp_path) -> None:
    port = free_port()
    process = start_demo_server_process(port, no_updates=False)
    runner = AsyncRunner()
    window = None
    manager = None
    target = tmp_path / "session.db"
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

        sessions.recording_button.click()
        page = window.recording_page
        assert isinstance(page, RecordingPage)
        assert window.editor_grid.has_editor(window._tool_key("recording"))

        page.path_edit.setText(str(target))
        assert page.start() is True
        assert page.is_recording()

        # The monitor of the same session feeds the recording tap.
        window._on_monitor_requested("ns=2;s=Temperature")
        monitor = window.monitor_page
        assert monitor is not None
        monitor.start()
        assert pump_until(qapp, lambda: monitor.model.rowCount() > 1, 30), monitor.status_label.text()
        assert pump_until(qapp, lambda: page.tap() is not None, 5)

        assert page.stop() is True
        assert not page.is_recording()
        assert "Recording stopped" in page.status_label.text()

        # The document says what it is, holds the values and names its gaps.
        connection = connect(target)
        try:
            assert check_document(connection)[0] == FORMAT
        finally:
            connection.close()
        assert _rows(target, "value_samples") > 0
        assert _rows(target, "transitions") >= 2
        assert _rows(target, "batches") >= 1

        monitor.stop()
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


def test_stopping_a_recording_that_never_started_is_refused(qapp, tmp_path) -> None:
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
    window = None
    try:
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=AppSettings(),
            layouts=LayoutStore(tmp_path / "layouts.json"),
            log_bus=LogBus(),
        )
        page = RecordingPage(runner, manager, AppSettings())
        try:
            assert page.stop() is False
            assert page.tap() is None
            page.path_edit.clear()
            assert page.start() is False
            assert "Name a recording file" in page.status_label.text()
        finally:
            page.shutdown()
            page.deleteLater()
    finally:
        if window is not None:
            window.shutdown()
        manager.shutdown()
        runner.stop()
        if window is not None:
            window.close()
            window.deleteLater()
        qapp.processEvents()


def test_a_recording_records_the_connection_transitions_it_observes(qapp, tmp_path) -> None:
    """Connect and disconnect are noted while the recording runs, never a credential."""
    port = free_port()
    process = start_demo_server_process(port)
    runner = AsyncRunner()
    window = None
    manager = None
    target = tmp_path / "transitions.db"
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
        sessions.recording_button.click()
        page = window.recording_page
        assert isinstance(page, RecordingPage)
        page.path_edit.setText(str(target))
        assert page.start() is True

        url = f"opc.tcp://127.0.0.1:{port}"
        sessions.endpoint_edit.setText(url)
        sessions.connect_button.click()
        assert pump_until(qapp, lambda: manager.active is not None and manager.active.is_connected, 60), (
            sessions.status_label.text()
        )
        sessions.disconnect_button.click()
        assert pump_until(qapp, lambda: not manager.active.is_connected, 30)
        assert page.stop() is True

        connection = connect(target)
        try:
            rows = connection.execute(
                "SELECT state, endpoint FROM transitions ORDER BY at_ns, id"
            ).fetchall()
        finally:
            connection.close()
        states = [state for state, _endpoint in rows]
        assert states[0] == "recording"
        assert "connected" in states and "disconnected" in states
        assert states[-1] == "recording-stopped"
        endpoints = [endpoint for state, endpoint in rows if state in ("connected", "disconnected")]
        assert endpoints == [url, url]
        # A transition row never carries a credential.
        assert all("password" not in endpoint.lower() for _state, endpoint in rows)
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
