"""The tap: live observations become rows, with their values preserved as text."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

from opcua_workbench.models import EventRecord, MonitorSample
from opcua_workbench.recording import (
    RecordingSession,
    ns_from_datetime,
    redact_row,
)


def _count(path, table: str) -> int:
    connection = sqlite3.connect(path)
    try:
        return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        connection.close()


def _rows(path, table: str) -> list[tuple]:
    connection = sqlite3.connect(path)
    try:
        return connection.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        connection.close()


def test_nanoseconds_keep_missing_timestamps_missing() -> None:
    assert ns_from_datetime(None) is None
    moment = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
    assert ns_from_datetime(moment) == int(moment.timestamp() * 1_000_000_000)


def test_a_monitor_sample_is_stored_with_every_timestamp(tmp_path) -> None:
    path = tmp_path / "rec.db"
    received = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
    source = received - timedelta(milliseconds=5)
    with RecordingSession(path, "s1") as recording:
        assert recording.tap.note_value(
            MonitorSample(
                node_id="ns=2;s=Temperature",
                value_text="21.5",
                status="Good",
                source_timestamp=source,
                received_at=received,
            )
        )
    rows = _rows(path, "value_samples")
    assert len(rows) == 1
    row = rows[0]
    # (id, batch_id, session, node_id, value_text, status, source_ns, server_ns, received_ns)
    assert row[2] == "s1"
    assert row[3] == "ns=2;s=Temperature"
    assert row[4] == "21.5"
    assert row[5] == "Good"
    assert row[6] == ns_from_datetime(source)
    assert row[7] is None
    assert row[8] == ns_from_datetime(received)


def test_an_event_keeps_its_fields_and_loses_credentials(tmp_path) -> None:
    path = tmp_path / "rec.db"
    with RecordingSession(path, "s1") as recording:
        assert recording.tap.note_event(
            EventRecord(
                event_type="i=2041",
                source_name="Server",
                source_node="i=2253",
                message="Demo event 1",
                severity=200,
                fields=(("AckedState/Id", "not stated"), ("password", "hunter2")),
            )
        )
    (row,) = _rows(path, "events")
    fields = json.loads(row[10])
    assert fields["AckedState/Id"] == "not stated"
    assert "password" not in fields
    assert row[6] == 200


def test_transitions_and_audits_are_recorded(tmp_path) -> None:
    path = tmp_path / "rec.db"
    recording = RecordingSession(path, "s1")
    recording.start()
    assert recording.tap.note_transition("connected", "opc.tcp://127.0.0.1:4840")
    assert recording.tap.note_audit("read", "succeeded", "ServerStatus")
    stats = recording.stop()

    assert stats.committed + stats.dropped == stats.offered
    # (id, batch_id, session, state, endpoint, at_ns)
    states = [row[3] for row in _rows(path, "transitions")]
    assert states == ["recording", "connected", "recording-stopped"]
    (audit,) = _rows(path, "audits")
    # (id, batch_id, session, operation, outcome, detail, at_ns)
    assert audit[3] == "read" and audit[4] == "succeeded" and audit[5] == "ServerStatus"


def test_the_session_reports_its_path_and_state(tmp_path) -> None:
    path = tmp_path / "rec.db"
    recording = RecordingSession(path, "s1")
    assert not recording.active
    recording.start()
    assert recording.active
    assert recording.path == path
    recording.stop()
    assert not recording.active
    assert _count(path, "batches") >= 1
    assert _count(path, "transitions") == 2


def test_redaction_is_the_last_line_of_defence() -> None:
    assert redact_row({"token": "x", "node_id": "i=1"}) == {"node_id": "i=1"}
