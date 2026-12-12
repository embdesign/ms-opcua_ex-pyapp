"""Integration proof: the product actually records, from the asyncio thread.

These tests drive the real pages against a demo-server subprocess, then reopen
the recording **offline** and assert what landed in the database. The point is
not that the store works (the unit tests prove that) but that the wiring does:
the tee is on the asyncio thread before the GUI, the connection transitions
reach the recording, the audit hooks fire, and hiding a page never disturbs a
running recording.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from opcua_workbench.gui.tabs.monitor_tab import NOTIFICATION_PAYLOAD
from opcua_workbench.models import STATUS_PASSED
from opcua_workbench.recording import open_recording
from opcua_workbench.session import open_session_context

from .gui_support import (
    close_window,
    connect_window,
    free_port,
    make_window,
    start_demo_server,
    stop_demo_server,
)


def _wait(qapp, predicate: Any, message: str, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return
        time.sleep(0.03)
    raise AssertionError(f"timed out waiting for {message}")


def _start_recording(window, name: str = "capture") -> Path:
    """Start the session's recorder (the page arrives in Increment 6).

    The store keeps its own path — under the config directory, which
    ``tests/conftest.py`` redirects to a temp dir — so the test reads back
    exactly the file the product wrote.
    """
    recorder = window.workspace.recording
    assert recorder is not None, "every session gets a recorder from the composition root"
    recorder.start(name=name, config={"endpoint": window.workspace.server_text})
    assert recorder.is_active()
    return Path(recorder.path)


# -- the composition root -------------------------------------------------------
def test_opening_a_session_context_creates_no_recording_file(tmp_path: Path) -> None:
    """Constructing a session performs no I/O: no file, no thread, no device."""
    target = tmp_path / "never-created.db"
    context = open_session_context(recording_path=target)
    assert context.recording is not None
    assert target.exists() is False
    assert context.recording.is_active() is False


def test_every_session_gets_a_recorder_from_the_composition_root(qapp, tmp_path) -> None:
    """``add_session`` never builds a store itself; each session owns one."""
    window = make_window(qapp, tmp_path)
    try:
        first = window.workspaces[0].recording
        assert first is not None
        second = window.add_session()
        assert second.recording is not None
        assert second.recording is not first
        assert second.recording.is_active() is False
        assert window.recordings == [first, second.recording]
    finally:
        close_window(window)


# -- live capture ---------------------------------------------------------------
def test_monitor_and_events_notifications_land_in_the_recording(qapp, tmp_path) -> None:
    port = free_port()
    server = start_demo_server(port, "--event-interval", "0.3")
    window = make_window(qapp, tmp_path)
    try:
        connect_window(window, port, qapp)
        target = _start_recording(window)

        monitor = window.monitor_page
        assert monitor.add_node("ns=2;s=Temperature")
        monitor.publishing_spin.setValue(200)
        monitor._on_start()
        _wait(qapp, lambda: monitor.notifications_table.rowCount() > 0, "monitor rows")

        events = window.events_page
        events.add_source_btn.click()
        events.publishing_spin.setValue(200)
        events._on_start()
        _wait(qapp, lambda: events.events_table.rowCount() > 0, "event rows")

        # The stored rows are the notifications the pages showed, by sequence.
        shown_samples = [
            monitor.notifications_table.row_model.cell_data(row, 0, NOTIFICATION_PAYLOAD)
            for row in range(monitor.notifications_table.rowCount())
        ]
        shown_events = events._event_payloads()
        assert shown_samples and shown_events

        monitor._on_stop()
        _wait(qapp, lambda: not monitor._running, "monitor stop")
        events._on_stop()
        _wait(qapp, lambda: not events._running, "events stop")
    finally:
        close_window(window)
        stop_demo_server(server)

    with open_recording(target) as catalog:
        segment_id = catalog.segments()[0].id
        samples = catalog.samples(segment_id)
        stored_events = catalog.events(segment_id)
    assert [row.sequence for row in samples] == [n.sequence for n in shown_samples]
    assert all(row.node_id == "ns=2;s=Temperature" for row in samples)
    assert all(row.value_text for row in samples), "value_text is stored, not only the JSON form"
    assert [row.sequence for row in stored_events] == [n.sequence for n in shown_events]
    assert all("Message" in (row.fields_json or "") for row in stored_events), (
        "the complete fields dict survives, not the page's 300-char cut"
    )


def test_a_killed_link_leaves_connection_rows_and_one_loss(qapp, tmp_path) -> None:
    """The three loss signals have no other consumer: the recording is their home."""
    port = free_port()
    server = start_demo_server(port)
    window = make_window(qapp, tmp_path)
    try:
        window._settings.auto_reconnect = False
        window.connection_page.auto_reconnect_check.setChecked(False)
        target = _start_recording(window, name="link")
        connect_window(window, port, qapp)

        stop_demo_server(server)  # the link dies for real
        _wait(
            qapp,
            lambda: window.connection_page.chip.text().startswith("Link lost"),
            "the chip to report the loss",
            timeout=60.0,
        )
        # The loss is reported once; further polls must not add rows.
        for _ in range(3):
            window.connection_page._on_state("disconnected")
            qapp.processEvents()
    finally:
        close_window(window)
        stop_demo_server(server)

    with open_recording(target) as catalog:
        segment_id = catalog.segments()[0].id
        rows = catalog.connections(segment_id)
    states = [row.state for row in rows]
    assert states.count("connected") == 1, states
    assert "disconnected" not in states  # the operator never disconnected; the link died
    assert states.count("connection_lost") == 1, states


def test_a_retried_link_records_reconnecting_and_a_restore(qapp, tmp_path) -> None:
    """With the supervisor on, a loss is a retry — recorded as such, never as final."""
    port = free_port()
    server = start_demo_server(port)
    window = make_window(qapp, tmp_path)
    try:
        window._settings.auto_reconnect = True
        window.connection_page.auto_reconnect_check.setChecked(True)
        target = _start_recording(window, name="retry")
        connect_window(window, port, qapp)

        page = window.connection_page
        page._on_state("disconnected")
        qapp.processEvents()
        page._on_state("connected")
        qapp.processEvents()
    finally:
        close_window(window)
        stop_demo_server(server)

    with open_recording(target) as catalog:
        segment_id = catalog.segments()[0].id
        states = [row.state for row in catalog.connections(segment_id)]
    assert "reconnecting" in states, states
    assert "connection_lost" not in states, states  # a retry in progress is never a loss
    assert states.count("connected") == 2, states  # the connect plus the restore


def test_a_test_run_and_a_condition_refresh_are_audited(qapp, tmp_path) -> None:
    port = free_port()
    server = start_demo_server(port, "--no-updates")
    window = make_window(qapp, tmp_path)
    try:
        connect_window(window, port, qapp)
        target = _start_recording(window, name="audit")

        tests = window.tests_page
        tests.window_spin.setValue(2.0)
        tests.latency_spin.setValue(3)
        tests._on_run()
        _wait(qapp, lambda: tests.run_result is not None, "the test run to finish", timeout=90.0)

        events = window.events_page
        events.add_source_btn.click()
        events._on_start()
        _wait(qapp, lambda: events._running, "the event subscription")
        events.refresh_conditions_btn.click()
        _wait(
            qapp,
            lambda: "ConditionRefresh on subscription" in events.status_label.text(),
            "the ConditionRefresh result",
        )
        events._on_stop()
        _wait(qapp, lambda: not events._running, "the event stop")
    finally:
        close_window(window)
        stop_demo_server(server)

    with open_recording(target) as catalog:
        segment_id = catalog.segments()[0].id
        audits = catalog.audits(segment_id)
    by_kind: dict[str, list[Any]] = {}
    for row in audits:
        by_kind.setdefault(row.kind, []).append(row)
    assert "functional-tests" in by_kind, [row.kind for row in audits]
    run = by_kind["functional-tests"][0]
    assert run.outcome == STATUS_PASSED
    assert run.kind == "functional-tests"
    assert "condition-refresh" in by_kind, [row.kind for row in audits]
    refresh = by_kind["condition-refresh"][0]
    assert refresh.operation == "ConditionRefresh"
    assert refresh.outcome == STATUS_PASSED


# -- display decisions never touch the session ----------------------------------
def test_hiding_pages_never_stops_a_running_recording(qapp, tmp_path) -> None:
    port = free_port()
    server = start_demo_server(port)
    window = make_window(qapp, tmp_path)
    try:
        connect_window(window, port, qapp)
        _start_recording(window, name="hidden")

        monitor = window.monitor_page
        assert monitor.add_node("ns=2;s=Temperature")
        monitor._on_start()
        _wait(qapp, lambda: monitor._running, "the monitor subscription")

        recorder = window.workspace.recording
        assert recorder is not None
        # Switching away hides the monitor page; recording and the session stay.
        window.show_tab(window.browser_page)
        qapp.processEvents()
        assert recorder.is_active() is True
        assert window.workspace.service.is_connected is True
        assert monitor._running is True

        # Hiding the whole session editor (a window page) changes nothing either.
        window.show_tab(window.logs_page)
        qapp.processEvents()
        assert recorder.is_active() is True
        assert monitor._running is True
    finally:
        close_window(window)
        stop_demo_server(server)


def test_closing_a_session_flushes_its_recorder(qapp, tmp_path) -> None:
    """A closed tab leaves a complete, closed segment — never a stuck 'recording' row."""
    port = free_port()
    server = start_demo_server(port)
    window = make_window(qapp, tmp_path)
    try:
        connect_window(window, port, qapp)
        target = _start_recording(window, name="closed")
        recorder = window.workspaces[0].recording
        assert recorder is not None

        monitor = window.monitor_page
        assert monitor.add_node("ns=2;s=Temperature")
        monitor._on_start()
        _wait(qapp, lambda: monitor.notifications_table.rowCount() > 0, "monitor rows")

        window.close_session(window.workspaces[0])
        _wait(qapp, lambda: not recorder.is_active(), "the recorder to stop")
    finally:
        close_window(window)
        stop_demo_server(server)

    with open_recording(target) as catalog:
        segment = catalog.segments()[0]
        assert segment.state == "closed", segment.state
        assert segment.stopped_utc, "a closed segment names when it stopped"
        assert catalog.samples(segment.id), "the final batch was committed, not stranded"
