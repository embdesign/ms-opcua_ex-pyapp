"""Schema guards: the versioned document identity and the row/column contract.

The ``batch`` table is the durability witness, so these tests pin the facts the
witness relies on: every recorded table carries ``batch_id``, every row class
matches its table exactly, and the writer/reader PRAGMAs are the documented
ones (WAL + NORMAL for the writer, read-only for a reader).
"""

from __future__ import annotations

import sqlite3

from opcua_workbench.models.recording import AUDIT_KINDS, RECORDING_FORMAT, CloseReason, GapKind, SegmentState
from opcua_workbench.recording import (
    DDL_STATEMENTS,
    READER_PRAGMAS,
    ROW_TABLES,
    SCHEMA_FIRST_VERSION,
    SCHEMA_VERSION,
    WRITER_PRAGMAS,
    AuditRow,
    ConnectionRow,
    EventRow,
    GapRow,
    ValueSampleRow,
)
from opcua_workbench.recording.schema import META_FORMAT_KEY, META_VERSION_KEY

_ROW_CLASSES = (ValueSampleRow, EventRow, ConnectionRow, AuditRow, GapRow)


def _fresh_database() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.executescript(";".join(DDL_STATEMENTS))
    return connection


def _table_columns(connection: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})").fetchall()]


def test_schema_version_is_a_supported_range() -> None:
    assert SCHEMA_FIRST_VERSION <= SCHEMA_VERSION == 1


def test_recording_format_matches_the_models_constant() -> None:
    assert RECORDING_FORMAT == "opcua-workbench-recording"


def test_writer_pragmas_are_the_documented_durability_set() -> None:
    pragmas = dict(WRITER_PRAGMAS)
    assert pragmas["journal_mode"] == "WAL"
    assert pragmas["synchronous"] == "NORMAL"
    assert int(pragmas["busy_timeout"]) > 0
    assert pragmas["foreign_keys"] == "ON"


def test_reader_pragmas_refuse_writes() -> None:
    pragmas = dict(READER_PRAGMAS)
    assert pragmas["query_only"] == "ON"


def test_every_row_table_carries_a_batch_witness_link() -> None:
    connection = _fresh_database()
    for table in ROW_TABLES:
        assert "batch_id" in _table_columns(connection, table), table
    witness = _table_columns(connection, "batch")
    for column in ("segment_id", "committed_utc", "rows", "counts_json", "first_id", "last_id"):
        assert column in witness, column


def test_row_classes_cover_their_tables_exactly() -> None:
    """The INSERT column set must equal the table's columns minus the rowid (order is free)."""
    connection = _fresh_database()
    for row_class in _ROW_CLASSES:
        columns = set(_table_columns(connection, row_class.table)) - {"id"}
        assert set(row_class.columns) == columns, row_class.table
        assert len(row_class.columns) == len(columns), row_class.table
        assert "id" not in row_class.columns, row_class.table


def test_row_values_line_up_with_their_columns() -> None:
    row = ValueSampleRow(
        segment_id=1,
        sequence=7,
        node_id="ns=2;s=Tag",
        status="Good",
        value_text="42",
        received_utc="2026-01-01T00:00:00Z",
        value_json="42",
        truncated=True,
    )
    assert len(row.values()) == len(row.columns)
    record = dict(zip(row.columns, row.values(), strict=True))
    assert record["node_id"] == "ns=2;s=Tag"
    assert record["truncated"] == 1
    assert record["batch_id"] is None
    assert record["stream_id"] is None


def test_ddl_creates_exactly_the_documented_tables() -> None:
    connection = _fresh_database()
    tables = {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    }
    assert tables == {"meta", "segment", "stream", "batch", *ROW_TABLES}


def test_meta_keys_are_the_documented_identity() -> None:
    assert (META_FORMAT_KEY, META_VERSION_KEY) == ("format", "version")


def test_storage_vocabularies_are_stable_strings() -> None:
    assert [state.value for state in SegmentState] == ["recording", "closing", "closed", "partial"]
    assert [reason.value for reason in CloseReason] == ["operator", "shutdown", "writer_error", "disk_full"]
    assert [kind.value for kind in GapKind] == [
        "backpressure",
        "writer_error",
        "disk_full",
        "shutdown",
        "overflow",
    ]
    assert AUDIT_KINDS == ("functional-tests", "condition-refresh", "guarded-operation")
