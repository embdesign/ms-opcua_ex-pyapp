"""Replay through the Recording page: file only, no connection, no server."""

from __future__ import annotations

import json
import sqlite3

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.recording_page import REPLAY_SPEEDS, RecordingPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.recording import EXPORT_FORMAT, RecordingStore, ValueRow

from .gui_support import pump_until

_MS = 1_000_000


def _write_recording(path, count: int = 12) -> None:
    """A finished recording, written by the storage core exactly as the app does."""
    store = RecordingStore(path)
    store.start()
    try:
        for index in range(count):
            store.offer(ValueRow("s1", "ns=2;s=Temperature", f"{index}", received_ns=index * 200 * _MS))
        assert store.flush(timeout=10.0)
    finally:
        store.close()


def _page(tmp_path, runner, manager, target) -> RecordingPage:
    page = RecordingPage(runner, manager, AppSettings())
    page.path_edit.setText(str(target))
    return page


def test_a_recording_replays_without_any_connection(qapp, tmp_path) -> None:
    target = tmp_path / "session.db"
    _write_recording(target)
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
    page = _page(tmp_path, runner, manager, target)
    try:
        assert manager.active is None, "a replay must need no session"
        assert page.load_replay() is True
        controller = page.replay
        assert controller is not None
        assert controller.row_count == 12
        assert controller.span_ns == 11 * 200 * _MS
        assert "12 row(s)" in page.replay_label.text()
        # Nothing is delivered before Play: the controller is paused, not the timer.
        assert page.play_button.isEnabled()
        assert page.replay_model.rowCount() == 0

        page.speed_combo.setCurrentIndex(REPLAY_SPEEDS.index(10.0))
        page.toggle_play()
        assert controller.playing is True
        assert pump_until(qapp, lambda: controller.finished, 20), page.position_label.text()
        assert page.replay_model.rowCount() == 12
        assert page.replay_model.data(page.replay_model.index(11, 3)) == "11"
        assert "12 of 12 row(s) delivered" in page.position_label.text()
        assert "Nothing was sent to a server" in page.status_label.text()

        # A seek moves the playhead and the table starts again from there.
        page.seek_slider.setValue(500)
        assert page.replay_model.rowCount() == 0
        assert "Seeked to" in page.status_label.text()
        assert page.replay is not None and 0 < page.replay.position_ns < page.replay.span_ns

        # Playing to the end again restarts from the beginning instead of freezing.
        page.toggle_play()
        assert pump_until(qapp, lambda: page.replay_model.rowCount() > 0, 20)
        page.toggle_play()
        assert controller.playing is False
        assert "Replay paused" in page.status_label.text()
    finally:
        page.shutdown()
        page.deleteLater()
        manager.shutdown()
        runner.stop()
        qapp.processEvents()


def test_a_file_that_is_not_a_recording_is_refused_by_name(qapp, tmp_path) -> None:
    foreign = tmp_path / "foreign.db"
    connection = sqlite3.connect(foreign)
    try:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
        connection.commit()
    finally:
        connection.close()
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
    page = _page(tmp_path, runner, manager, foreign)
    try:
        assert page.load_replay() is False
        assert "not an OPC UA Workbench recording" in page.status_label.text()
        assert page.play_button.isEnabled() is False
        assert page.replay is None

        page.path_edit.setText(str(tmp_path / "missing.db"))
        assert page.load_replay() is False
        assert "There is no recording at" in page.status_label.text()
    finally:
        page.shutdown()
        page.deleteLater()
        manager.shutdown()
        runner.stop()
        qapp.processEvents()


def test_the_export_buttons_write_the_coverage_document(qapp, tmp_path, monkeypatch) -> None:
    target = tmp_path / "session.db"
    _write_recording(target)
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
    page = _page(tmp_path, runner, manager, target)
    exported = tmp_path / "exported.json"
    try:
        monkeypatch.setattr(
            "opcua_workbench.gui.pages.recording_page.QFileDialog.getSaveFileName",
            lambda *args, **kwargs: (str(exported), "JSON export (*.json)"),
        )
        page._on_export_json()
        assert pump_until(qapp, lambda: exported.exists(), 30), page.status_label.text()
        document = json.loads(exported.read_text(encoding="utf-8"))
        assert document["format"] == EXPORT_FORMAT
        assert document["coverage"]["value_rows"] == 12
        assert len(document["rows"]) == 12
        assert pump_until(qapp, lambda: "Wrote exported.json" in page.status_label.text(), 30)
        assert "12 value row(s)" in page.status_label.text()

        # An export needs no replay and no connection, but it does need a file.
        page.path_edit.setText(str(tmp_path / "nowhere.db"))
        page._on_export_json()
        assert pump_until(
            qapp, lambda: "The export failed" in page.status_label.text(), 30
        ), page.status_label.text()
    finally:
        page.shutdown()
        page.deleteLater()
        manager.shutdown()
        runner.stop()
        qapp.processEvents()
