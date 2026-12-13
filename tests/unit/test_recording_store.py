"""The recording storage core: schema identity, batches, conservation and gaps."""

from __future__ import annotations

import sqlite3

import pytest

from opcua_workbench.recording import (
    FORMAT,
    VERSION,
    AuditRow,
    EventRow,
    RecordingStore,
    TransitionRow,
    ValueRow,
    check_document,
    connect,
    redact_row,
)


def _value(index: int, session: str = "s1") -> ValueRow:
    return ValueRow(
        session=session,
        node_id="ns=2;s=Temperature",
        value_text=f"{index}.0",
        received_ns=index,
    )


def _count(path, table: str) -> int:
    connection = sqlite3.connect(path)
    try:
        return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        connection.close()


def test_the_database_is_wal_and_names_itself(tmp_path) -> None:
    path = tmp_path / "rec.db"
    connection = connect(path)
    try:
        mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
        assert check_document(connection) == (FORMAT, VERSION)
    finally:
        connection.close()


def test_a_newer_document_is_refused_by_name(tmp_path) -> None:
    path = tmp_path / "newer.db"
    connection = connect(path)
    try:
        connection.execute("UPDATE meta SET value = ? WHERE key = 'version'", (str(VERSION + 1),))
        with pytest.raises(ValueError, match="newer build"):
            check_document(connection)
    finally:
        connection.close()


def test_a_foreign_file_is_refused_by_name(tmp_path) -> None:
    path = tmp_path / "other.db"
    connection = connect(path)
    try:
        connection.execute("UPDATE meta SET value = 'something-else' WHERE key = 'format'")
        with pytest.raises(ValueError, match="not an OPC UA Workbench recording"):
            check_document(connection)
    finally:
        connection.close()


def test_every_offered_row_is_committed_in_batches(tmp_path) -> None:
    path = tmp_path / "rec.db"
    with RecordingStore(path, batch_size=50) as store:
        for index in range(120):
            assert store.offer(_value(index)) is True
        assert store.flush(10.0)
        stats = store.stats()
        assert stats.offered == 120
        assert stats.committed == 120
        assert stats.dropped == 0
        assert stats.batches >= 3
        assert stats.gaps == 0
        assert stats.committed + stats.dropped == stats.offered
    assert _count(path, "value_samples") == 120
    assert _count(path, "batches") >= 3


def test_the_newest_rows_are_dropped_when_the_queue_is_full(tmp_path) -> None:
    path = tmp_path / "rec.db"
    store = RecordingStore(path, batch_size=10, max_pending=5)
    # Nothing runs yet: every accepted row fits, the rest are dropped, and the
    # drop is counted before a single byte is written.
    accepted = [store.offer(_value(index)) for index in range(12)]
    assert accepted.count(True) == 5
    assert accepted.count(False) == 7
    assert store.stats().dropped == 7

    store.start()
    assert store.flush(10.0)
    store.close()

    stats_store = store.stats()
    assert stats_store.committed == 5
    assert stats_store.dropped == 7
    assert stats_store.committed + stats_store.dropped == stats_store.offered
    assert _count(path, "value_samples") == 5
    # The gap is persisted as evidence, with the number of lost rows.
    connection = sqlite3.connect(path)
    try:
        dropped = [row[0] for row in connection.execute("SELECT dropped FROM gaps")]
    finally:
        connection.close()
    assert sum(dropped) == 7


def test_every_row_kind_round_trips_with_redacted_fields(tmp_path) -> None:
    path = tmp_path / "rec.db"
    with RecordingStore(path) as store:
        assert store.offer(_value(1))
        assert store.offer(
            EventRow(
                session="s1",
                event_type="i=2041",
                source_name="Server",
                source_node="i=2253",
                message="Demo event 1",
                received_ns=10,
                severity=200,
                fields=(("Message", "Demo event 1"), ("password", "hunter2")),
            )
        )
        assert store.offer(
            TransitionRow(session="s1", state="connected", endpoint="opc.tcp://x", at_ns=11)
        )
        assert store.offer(
            AuditRow(session="s1", operation="read", outcome="succeeded", at_ns=12, detail="value")
        )
        assert store.flush(10.0)
    assert _count(path, "events") == 1
    assert _count(path, "transitions") == 1
    assert _count(path, "audits") == 1

    connection = sqlite3.connect(path)
    try:
        fields = connection.execute("SELECT fields FROM events").fetchone()[0]
    finally:
        connection.close()
    assert "Message" in fields
    assert "hunter2" not in fields


def test_redact_row_drops_credential_keys() -> None:
    payload = {"password": "x", "private_key": "y", "token": "z", "value": "1"}
    assert redact_row(payload) == {"value": "1"}
