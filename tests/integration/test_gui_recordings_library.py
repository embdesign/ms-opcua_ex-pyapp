"""The Recordings library: listing, a retention plan, and one confirmed deletion."""

from __future__ import annotations

import sqlite3

from opcua_workbench.config import AppSettings
from opcua_workbench.gui.pages import recordings_page
from opcua_workbench.gui.pages.recordings_page import RecordingsPage
from opcua_workbench.recording import RecordingStore, ValueRow


def _record(path, count: int = 3) -> None:
    store = RecordingStore(path)
    store.start()
    try:
        for index in range(count):
            store.offer(ValueRow("s1", "ns=2;s=A", str(index), received_ns=index))
        assert store.flush(timeout=10.0)
    finally:
        store.close()


def _page(directory, settings: AppSettings | None = None, protected=None) -> RecordingsPage:
    return RecordingsPage(settings or AppSettings(), directory=directory, protected_provider=protected)


def test_the_library_lists_recordings_and_never_deletes_while_retention_is_off(qapp, tmp_path) -> None:
    _record(tmp_path / "session-a.db", 4)
    foreign = tmp_path / "foreign.db"
    connection = sqlite3.connect(foreign)
    try:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
        connection.commit()
    finally:
        connection.close()

    page = _page(tmp_path)
    try:
        assert page.model.rowCount() == 2
        entries = {entry.file.path.name: entry for entry in page.model.entries()}
        assert entries["session-a.db"].state == "recording"
        assert entries["session-a.db"].values == 4
        assert entries["foreign.db"].state.startswith("not a recording")
        assert entries["foreign.db"].values is None
        # The foreign file is listed, not hidden, and carries no invented counts.
        assert "Retention is off" in page.policy_label.text()
        assert "never deleted here" in page.status_label.text()

        plan = page.plan()
        # Off by default: the plan exists, but it removes nothing and the button is dead.
        assert plan.deletions == ()
        assert page.delete_button.isEnabled() is False
        assert "Recording retention is off" in page.status_label.text()
        assert "Skipped (not a recording" in page.plan_view.toPlainText()
        assert page.delete_planned() is False
        assert (tmp_path / "session-a.db").exists()
    finally:
        page.shutdown()
        page.deleteLater()
        qapp.processEvents()


def test_an_enabled_plan_removes_only_the_files_it_names_after_confirmation(qapp, tmp_path, monkeypatch) -> None:
    _record(tmp_path / "old.db", 2)
    _record(tmp_path / "new.db", 2)
    settings = AppSettings(recording_retention_enabled=True)
    # Zero days of age limit: both files are "too old" the moment the plan runs.
    settings.recording_retention_days = 0.0
    settings.recording_retention_megabytes = 0

    asked: list[str] = []
    monkeypatch.setattr(
        recordings_page,
        "ask_confirmation",
        lambda parent, title, text: (asked.append(text), True)[1],
    )
    page = _page(tmp_path, settings)
    try:
        plan = page.plan()
        assert {decision.file.path.name for decision in plan.deletions} == {"old.db", "new.db"}
        assert page.delete_button.isEnabled() is True
        assert "REMOVE  old.db" in page.plan_view.toPlainText()

        assert page.delete_planned() is True
        assert asked and "cannot be undone" in asked[0]
        assert not (tmp_path / "old.db").exists()
        assert not (tmp_path / "new.db").exists()
        assert "Retention:" in page.status_label.text()
        assert page.model.rowCount() == 0
    finally:
        page.shutdown()
        page.deleteLater()
        qapp.processEvents()


def test_a_declined_confirmation_deletes_nothing(qapp, tmp_path, monkeypatch) -> None:
    _record(tmp_path / "kept.db", 2)
    settings = AppSettings(recording_retention_enabled=True)
    settings.recording_retention_days = 0.0
    monkeypatch.setattr(recordings_page, "ask_confirmation", lambda *args, **kwargs: False)

    page = _page(tmp_path, settings)
    try:
        page.plan()
        assert page.delete_planned() is False
        assert (tmp_path / "kept.db").exists()
        assert "not confirmed" in page.status_label.text()
    finally:
        page.shutdown()
        page.deleteLater()
        qapp.processEvents()


def test_a_recording_in_use_is_protected_from_the_plan(qapp, tmp_path) -> None:
    active = tmp_path / "active.db"
    _record(active, 2)
    _record(tmp_path / "spare.db", 2)
    settings = AppSettings(recording_retention_enabled=True)
    settings.recording_retention_days = 0.0

    page = _page(tmp_path, settings, protected=lambda: {active})
    try:
        plan = page.plan()
        reasons = {decision.file.path.name: decision.reason for decision in plan.decisions}
        assert reasons["active.db"] == "in use by this session"
        assert [decision.file.path.name for decision in plan.deletions] == ["spare.db"]
        assert "kept" in plan.describe() or "kept" in page.status_label.text()
    finally:
        page.shutdown()
        page.deleteLater()
        qapp.processEvents()
