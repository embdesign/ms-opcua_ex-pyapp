"""The two recording pages, driven headlessly against the real store.

These tests prove the *wiring* Increment 6 added: the session **Recording** page
starts and stops the composition root's writer and shows what reached the
database; the window **Recordings** page opens a file read-only and replays it
**offline**; the three registry commands reach the pages; the settings editor
renders the new keys; and the honesty rules hold — a dropped row is named in the
status line, a hidden page never stops a recording, a disconnect never stops a
recording, and opening or replaying a recording contacts no device.

Every blocking read runs on the runner's executor, so each assertion that
depends on a background read pumps the Qt loop until the callback landed.
"""

from __future__ import annotations

import importlib.abc
import socket
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from opcua_workbench.config import AppSettings
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.tabs.recording_tab import RecordingTab
from opcua_workbench.gui.tabs.recordings_tab import RecordingsTab
from opcua_workbench.recording import RecordingCatalog, RecordingStore, ValueSampleRow
from opcua_workbench.settings_registry import SETTINGS_BY_KEY

from .gui_support import close_window, make_window, pump

pytestmark = pytest.mark.integration

WRITER_THREAD = "opcua-recording-writer"
UTC = "2026-01-01T00:00:00Z"

#: The eight persisted recording settings the settings editor must render.
RECORDING_KEYS = (
    "recording_directory",
    "recording_queue_capacity",
    "recording_batch_size",
    "recording_flush_interval_ms",
    "recording_prune_enabled",
    "recording_max_age_days",
    "recording_max_total_megabytes",
    "last_recording_path",
)


def _sample(sequence: int, node_id: str = "ns=2;s=Tag") -> ValueSampleRow:
    return ValueSampleRow(
        segment_id=0,
        sequence=sequence,
        node_id=node_id,
        status="Good",
        value_text=str(sequence),
        value_json=str(sequence),
        received_utc=UTC,
    )


def _record_file(tmp_path: Path, name: str, rows: int) -> Path:
    """Write a small closed recording through the real store and return its path."""
    path = tmp_path / name
    store = RecordingStore(str(path), session_name="S1", endpoint_url="opc.tcp://lab:4840", batch_size=20)
    store.start(name="shift-A")
    for i in range(rows):
        assert store.submit(_sample(i)) is True
    store.close()
    return path


def _stalling_factory(
    needle: str, block: threading.Event, release: threading.Event
) -> Any:
    """A connection class that parks the writer once, on its first batch INSERT."""

    class Stalling(sqlite3.Connection):
        def execute(self, sql, *args):  # type: ignore[no-untyped-def]
            if needle in sql and threading.current_thread().name == WRITER_THREAD and not release.is_set():
                block.set()
                release.wait(30.0)
            return super().execute(sql, *args)

    def factory(file: str) -> sqlite3.Connection:
        connection = Stalling(file, timeout=5.0)
        connection.row_factory = sqlite3.Row
        return connection

    return factory


class _ForbiddenFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):  # type: ignore[no-untyped-def]
        if fullname == "asyncua" or fullname.startswith("asyncua."):
            raise ImportError(f"the recordings page must not import {fullname!r}")
        return None


def _poison_device_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse every socket and every asyncua import (call after the runner started)."""

    def _blocked(*args: object, **kwargs: object) -> None:
        raise AssertionError("the recordings page must not touch the network")

    for name in ("socket", "create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, _blocked)
    monkeypatch.setattr(socket.socket, "connect", _blocked, raising=False)
    import sys

    monkeypatch.setattr(sys, "meta_path", [_ForbiddenFinder(), *sys.meta_path])


# -- the session Recording page ------------------------------------------------
def test_start_and_stop_through_the_page_persist_rows(qapp, tmp_path) -> None:
    """The page drives the composition root's writer; the rows land in the file."""
    window = make_window(qapp, tmp_path)
    try:
        page = window.workspace.recording_page
        store = window.workspace.recording
        assert store is not None
        page.name_edit.setText("shift-A")
        page.start_recording()
        # Wait for the page's own started callback, not just the store's flip:
        # the status line is written by the executor result landing on the GUI thread.
        pump(qapp, lambda: "Recording" in page.status_label.text(), message="the started sentence")
        assert "shift-A" in page.status_label.text()

        for i in range(12):
            assert store.submit(_sample(i)) is True

        page.stop_recording()
        pump(qapp, lambda: "closed" in page.status_label.text().lower(), message="the stopped sentence")
        # The stopped sentence is honest about what reached the database.
        assert "12 value(s)" in page.status_label.text()
        path = Path(store.path)
    finally:
        close_window(window)

    with RecordingCatalog(path) as catalog:
        segment_id = catalog.segments()[0].id
        rows = catalog.samples(segment_id)
    assert len(rows) == 12
    assert [row.sequence for row in rows] == list(range(12))


def test_the_status_line_names_the_drop_counter(qapp, tmp_path) -> None:
    """Backpressure is never silent: the running status line names the drops and gaps."""
    runner = AsyncRunner()
    runner.start()
    release = threading.Event()
    block = threading.Event()
    factory = _stalling_factory("INSERT INTO batch", block, release)
    store = RecordingStore(
        str(tmp_path / "drop.db"), queue_capacity=50, batch_size=20, connection_factory=factory
    )
    page = RecordingTab(runner, AppSettings(), store)
    try:
        page.start_recording()
        pump(qapp, lambda: store.is_active(), message="the recording to start")
        # The writer parks at its first batch INSERT once rows arrive; the queue
        # behind it overflows and the newest rows are dropped.
        for i in range(2_000):
            store.submit(_sample(i))
        assert block.wait(5.0), "the writer never reached its first batch"
        release.set()
        # Let the writer commit the batch (which flushes the gap evidence) while it
        # is still active, then refresh so the status line reflects the counters.
        pump(qapp, lambda: store.status().gap_count > 0, message="the gap evidence to commit")
        page._refresh()
        pump(qapp, lambda: "dropped" in page.status_label.text().lower(), message="the drop counter in the status")
        text = page.status_label.text().lower()
        assert "dropped" in text
        assert "gap" in text
    finally:
        page.shutdown()
        store.close(timeout=15.0)
        runner.stop()


def test_the_options_row_names_every_non_default(qapp, tmp_path) -> None:
    """A collapsed options row must name what it is hiding."""
    window = make_window(qapp, tmp_path)
    try:
        page = window.workspace.recording_page
        assert page.options.toggle_text()  # default: no hidden summary
        page.keep_spin.setValue(page.keep_spin.value() + 500)
        page.refresh_spin.setValue(500)
        page.node_filter_edit.setText("ns=2;s=Temperature")
        summary = page.options.toggle_text()
        assert "keep" in summary and "refresh" in summary and "filter" in summary
    finally:
        close_window(window)


def test_recording_tables_carry_an_accessible_name(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        assert window.workspace.recording_page.table.accessibleName().startswith("Table:")
        assert window.recordings_page.library_table.accessibleName().startswith("Table:")
        assert window.recordings_page.viewer_table.accessibleName().startswith("Table:")
    finally:
        close_window(window)


def test_hiding_the_page_and_a_disconnect_never_stop_a_recording(qapp, tmp_path) -> None:
    """The page follows the store, not the link or the visible tab."""
    window = make_window(qapp, tmp_path)
    try:
        page = window.workspace.recording_page
        store = window.workspace.recording
        assert store is not None
        # The page is deliberately outside the connection fan-out.
        assert page not in window.workspace._session_pages

        page.start_recording()
        pump(qapp, lambda: store.is_active(), message="the recording to start")

        # Hide the page behind another, then a disconnect — neither may stop it.
        window.show_tab(window.workspace.server_page)
        qapp.processEvents()
        page.set_connected(False)
        window.workspace._on_disconnected()
        qapp.processEvents()
        assert store.is_active() is True
    finally:
        close_window(window)


# -- the window Recordings page ------------------------------------------------
def test_the_recordings_page_lists_and_opens_a_file(qapp, tmp_path) -> None:
    runner = AsyncRunner()
    runner.start()
    page = RecordingsTab(runner, AppSettings())
    try:
        _record_file(tmp_path, "one.db", 6)
        page.folder_edit.setText(str(tmp_path))
        page._refresh_library()
        pump(qapp, lambda: page.library_table.row_model.rowCount() == 1, message="the library to list one file")

        page.library_table.selectRow(0)
        assert page.open_btn.isEnabled()
        assert page.open_recording(tmp_path / "one.db") is True
        pump(qapp, lambda: page.viewer_table.row_model.rowCount() == 6, message="the viewer to fill")
        assert "read-only" in page.status_label.text().lower()
        assert page._settings.last_recording_path == str(tmp_path / "one.db")
    finally:
        page.shutdown()
        runner.stop()


def test_a_foreign_file_is_refused_by_name(qapp, tmp_path) -> None:
    runner = AsyncRunner()
    runner.start()
    page = RecordingsTab(runner, AppSettings())
    try:
        bogus = tmp_path / "not-a-recording.db"
        bogus.write_bytes(b"this is not a recording")
        assert page.open_recording(bogus) is False
        assert "could not be opened" in page.status_label.text()
    finally:
        page.shutdown()
        runner.stop()


def test_opening_and_replaying_a_recording_contacts_no_device(qapp, tmp_path, monkeypatch) -> None:
    """A replay is a view of rows already on disk: no socket, no asyncua, no client."""
    runner = AsyncRunner()
    runner.start()
    page = RecordingsTab(runner, AppSettings())
    try:
        path = _record_file(tmp_path, "replay.db", 5)
        _poison_device_routes(monkeypatch)  # after the loop started; SQLite needs no socket

        assert page.open_recording(path) is True
        pump(qapp, lambda: page.viewer_table.row_model.rowCount() == 5, message="the viewer to fill offline")

        page._step()  # builds the timeline off-thread, then emits exactly one row
        pump(qapp, lambda: "from the recording, not the device" in page.replay_label.text(), message="the replay label")
        assert "from the recording, not the device" in page.replay_label.text()
    finally:
        page.shutdown()
        runner.stop()


# -- commands, settings, registry ----------------------------------------------
def test_the_recording_commands_run_through_the_registry(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        store = window.workspace.recording
        assert store is not None

        assert window.commands.trigger("recording.start") is True
        pump(qapp, lambda: store.is_active(), message="the command to start the recording")
        assert window.current_page_id() == "recording"

        assert window.commands.trigger("recording.stop") is True
        pump(qapp, lambda: not store.is_active(), message="the command to stop the recording")

        assert window.commands.trigger("recording.open") is True
        qapp.processEvents()
        assert window.current_page_id() == "recordings"
    finally:
        close_window(window)


def test_the_settings_dialog_renders_the_recording_keys(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window._show_settings()
        dialog = window._settings_dialog
        assert dialog is not None
        for key in RECORDING_KEYS:
            assert key in SETTINGS_BY_KEY
            assert key in dialog._rows, key
    finally:
        close_window(window)
