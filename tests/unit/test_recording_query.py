"""The recording reader: bounded row queries that say what they left out."""

from __future__ import annotations

import sqlite3

import pytest

from opcua_workbench.recording import RecordingStore, ValueRow, gap_rows, row_counts
from opcua_workbench.recording.query import value_rows


def _write(path, rows: list[ValueRow]) -> None:
    store = RecordingStore(path)
    store.start()
    try:
        for row in rows:
            store.offer(row)
        assert store.flush(timeout=10.0)
    finally:
        store.close()


def _four(path) -> None:
    _write(
        path,
        [
            ValueRow("s1", "ns=2;s=A", "1", received_ns=10),
            ValueRow("s1", "ns=2;s=A", "2", received_ns=20),
            ValueRow("s1", "ns=2;s=B", "3", received_ns=30),
            ValueRow("s2", "ns=2;s=A", "4", received_ns=40),
        ],
    )


def test_value_rows_come_back_in_receive_order(tmp_path) -> None:
    path = tmp_path / "rec.db"
    _four(path)
    rows, truncated = value_rows(path)
    assert truncated is False
    assert [row.value_text for row in rows] == ["1", "2", "3", "4"]
    assert [row.received_ns for row in rows] == [10, 20, 30, 40]


def test_value_rows_filter_by_session_and_by_node(tmp_path) -> None:
    path = tmp_path / "rec.db"
    _four(path)
    assert [row.value_text for row in value_rows(path, sessions=["s2"])[0]] == ["4"]
    assert [row.value_text for row in value_rows(path, nodes=["ns=2;s=B"])[0]] == ["3"]
    both, _ = value_rows(path, sessions=["s1"], nodes=["ns=2;s=A"])
    assert [row.value_text for row in both] == ["1", "2"]


def test_a_bound_is_reported_not_hidden(tmp_path) -> None:
    path = tmp_path / "rec.db"
    _four(path)
    rows, truncated = value_rows(path, limit=3)
    assert len(rows) == 3
    assert truncated is True
    exact, exact_truncated = value_rows(path, limit=4)
    assert len(exact) == 4
    assert exact_truncated is False


def test_counts_and_gaps_read_the_document_that_was_written(tmp_path) -> None:
    path = tmp_path / "rec.db"
    _four(path)
    counts = row_counts(path)
    assert counts["value_samples"] == 4
    assert counts["batches"] >= 1
    assert gap_rows(path) == []


def test_reading_a_foreign_file_neither_adopts_nor_changes_it(tmp_path) -> None:
    foreign = tmp_path / "foreign.db"
    connection = sqlite3.connect(foreign)
    try:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
        connection.execute("INSERT INTO unrelated VALUES ('kept')")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ValueError) as excinfo:
        value_rows(foreign)
    assert "not an OPC UA Workbench recording" in str(excinfo.value)

    # Reading is not writing: the file still holds exactly what it held before, and
    # the recording schema was not stamped into it.
    connection = sqlite3.connect(foreign)
    try:
        tables = sorted(
            name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        )
        assert tables == ["unrelated"]
        assert connection.execute("SELECT value FROM unrelated").fetchall() == [("kept",)]
    finally:
        connection.close()


def test_a_missing_file_is_reported_by_name(tmp_path) -> None:
    with pytest.raises(FileNotFoundError) as excinfo:
        value_rows(tmp_path / "nowhere.db")
    assert "There is no recording at" in str(excinfo.value)
