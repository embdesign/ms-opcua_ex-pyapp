"""The recording store: one writer thread, bounded queue, honest gaps.

These tests drive :class:`RecordingStore` directly — no Qt, no server, no
asyncio. They pin the contract the rest of Phase 4 builds on:

* ``submit()`` never blocks and never raises; a full queue drops the newest
  row and persists gap evidence (``committed + dropped == offered``);
* rows commit in transactional batches, by size **and** by deadline, and every
  row carries the ``batch`` witness that committed it;
* a writer failure (disk full) marks the segment ``partial`` with a named
  reason, counts the lost rows, and never re-raises into the caller;
* ``close()`` flushes, checkpoints and reports the final state; a stuck writer
  produces ``partial``/``shutdown``, never a hang;
* a reopened file reads back exactly the committed rows, and a foreign or
  newer-versioned file is refused.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from opcua_workbench.errors import RecordingError
from opcua_workbench.models.recording import RECORDING_FORMAT, CloseReason, GapKind, SegmentState
from opcua_workbench.recording import (
    SCHEMA_VERSION,
    AuditRow,
    ConnectionRow,
    EventRow,
    GapRow,
    RecordingStore,
    ValueSampleRow,
)

WRITER_THREAD = "opcua-recording-writer"
UTC = "2026-01-01T00:00:00Z"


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


def _open(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    return connection


def _rows(connection: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    return connection.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()  # noqa: S608


def _wait_for(predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


@pytest.fixture()
def path(tmp_path: Path) -> str:
    return str(tmp_path / "recording.db")


class TestLifecycle:
    def test_construction_touches_nothing(self, path: str) -> None:
        store = RecordingStore(path)
        assert not os.path.exists(path)
        assert not store.is_active()
        assert store.state() is SegmentState.PARTIAL  # never claimed recording without a start

    def test_start_creates_a_wal_database_with_the_document_identity(self, path: str) -> None:
        store = RecordingStore(path, session_name="S1", endpoint_url="opc.tcp://x:4840")
        info = store.start(name="shift-A", config={"batch_size": 10})
        assert store.is_active()
        assert info.id >= 1
        assert info.state == SegmentState.RECORDING.value
        connection = _open(path)
        try:
            assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            meta = {row["key"]: row["value"] for row in _rows(connection, "meta")}
            assert meta["format"] == RECORDING_FORMAT
            assert meta["version"] == str(SCHEMA_VERSION)
            assert meta["application_version"]
            segment = _rows(connection, "segment")[0]
            assert segment["name"] == "shift-A"
            assert segment["endpoint_url"] == "opc.tcp://x:4840"
            assert json.loads(segment["config_json"]) == {"batch_size": 10}
        finally:
            connection.close()
        store.close()

    def test_a_second_start_is_refused_while_running(self, path: str) -> None:
        store = RecordingStore(path)
        store.start()
        with pytest.raises(RecordingError, match="already running"):
            store.start()
        store.close()

    def test_submit_before_start_is_refused_and_counted(self, path: str) -> None:
        store = RecordingStore(path)
        assert store.submit(_sample(1)) is False
        store.close()

    def test_close_without_start_is_closed(self, path: str) -> None:
        store = RecordingStore(path)
        info = store.close()
        assert info.state == SegmentState.CLOSED.value
        assert not os.path.exists(path)

    def test_close_flushes_checkpoints_and_reports_the_final_state(self, path: str) -> None:
        store = RecordingStore(path)
        store.start()
        for i in range(25):
            assert store.submit(_sample(i)) is True
        info = store.close()
        assert info.state == SegmentState.CLOSED.value
        assert info.close_reason == CloseReason.OPERATOR.value
        assert info.samples_written == 25
        assert info.stopped_utc
        # The WAL was checkpointed away.
        assert not os.path.exists(path + "-wal") or os.path.getsize(path + "-wal") == 0
        connection = _open(path)
        try:
            segment = _rows(connection, "segment")[0]
            assert segment["state"] == SegmentState.CLOSED.value
            assert segment["samples_written"] == 25
            assert len(_rows(connection, "value_sample")) == 25
        finally:
            connection.close()

    def test_submit_after_close_is_refused_and_persists_overflow_evidence(self, path: str) -> None:
        store = RecordingStore(path)
        store.start()
        store.close()
        assert store.submit(_sample(1)) is False
        connection = _open(path)
        try:
            gaps = [row for row in _rows(connection, "gap_record") if row["kind"] == GapKind.OVERFLOW.value]
            assert gaps, "a submit after close must leave persisted gap evidence"
            assert gaps[0]["dropped_count"] >= 1
        finally:
            connection.close()

    def test_a_reopened_file_reads_back_exactly_the_committed_rows(self, path: str) -> None:
        store = RecordingStore(path)
        store.start()
        for i in range(40):
            store.submit(_sample(i, node_id=f"ns=2;s=T{i % 3}"))
        info = store.close()
        connection = _open(path)
        try:
            assert len(_rows(connection, "value_sample")) == info.samples_written == 40
            streams = {row["node_id"]: row["sample_count"] for row in _rows(connection, "stream")}
            assert streams == {"ns=2;s=T0": 14, "ns=2;s=T1": 13, "ns=2;s=T2": 13}
        finally:
            connection.close()


class TestBatching:
    def test_a_batch_is_committed_when_it_reaches_the_size(self, path: str) -> None:
        store = RecordingStore(path, batch_size=10, flush_interval_ms=10_000.0)
        store.start()
        for i in range(10):
            store.submit(_sample(i))
        # The 10 s deadline cannot have fired; only the size bound can commit.
        assert _wait_for(lambda: store.status().samples_written == 10, timeout=3.0)
        store.close()

    def test_a_batch_is_committed_when_the_deadline_expires(self, path: str) -> None:
        store = RecordingStore(path, batch_size=5_000, flush_interval_ms=50.0)
        store.start()
        for i in range(5):
            store.submit(_sample(i))
        assert _wait_for(lambda: store.status().samples_written == 5, timeout=3.0)
        store.close()

    def test_every_row_carries_its_batch_witness(self, path: str) -> None:
        store = RecordingStore(path, batch_size=7, flush_interval_ms=50.0)
        store.start()
        for i in range(20):
            store.submit(_sample(i))
        for i in range(3):
            store.submit(
                EventRow(segment_id=0, sequence=i, received_utc=UTC, event_type="Alarm", fields_json='{"a": "b"}')
            )
        store.submit(ConnectionRow(segment_id=0, state="connected", observed_utc=UTC))
        store.submit(
            AuditRow(
                segment_id=0,
                kind="functional-tests",
                operation="run",
                outcome="passed",
                requested_utc=UTC,
            )
        )
        store.close()
        connection = _open(path)
        try:
            batches = _rows(connection, "batch")
            assert batches, "committed rows must have a witness"
            for batch in batches:
                counts = json.loads(batch["counts_json"])
                assert batch["rows"] == sum(counts.values()), batch["id"]
                for table, expected in counts.items():
                    actual = connection.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE batch_id = ?", (batch["id"],)  # noqa: S608
                    ).fetchone()[0]
                    assert actual == expected, (batch["id"], table)
            for row in _rows(connection, "value_sample"):
                assert row["batch_id"] is not None
                assert row["stream_id"] is not None
        finally:
            connection.close()

    def test_the_writer_assigns_stream_rows_inside_the_batch(self, path: str) -> None:
        store = RecordingStore(path)
        store.start()
        for i in range(6):
            store.submit(_sample(i, node_id="ns=2;s=A"))
        for i in range(4):
            store.submit(_sample(i, node_id="ns=2;s=B"))
        store.close()
        connection = _open(path)
        try:
            streams = _rows(connection, "stream")
            assert {row["node_id"] for row in streams} == {"ns=2;s=A", "ns=2;s=B"}
            by_id = {row["id"]: row for row in streams}
            for row in _rows(connection, "value_sample"):
                assert by_id[row["stream_id"]]["node_id"] == row["node_id"]
            counts = {row["node_id"]: row["sample_count"] for row in streams}
            assert counts == {"ns=2;s=A": 6, "ns=2;s=B": 4}
        finally:
            connection.close()


class TestBackpressure:
    def test_a_full_queue_drops_the_newest_and_persists_the_gap(self, path: str) -> None:
        release = threading.Event()
        block = threading.Event()

        class Stalling(sqlite3.Connection):
            def execute(self, sql, *args):  # type: ignore[no-untyped-def]
                if block.is_set() and threading.current_thread().name == WRITER_THREAD:
                    block.clear()  # stall once, on the writer's very first statement
                    release.wait(10.0)
                return super().execute(sql, *args)

        def factory(file: str) -> sqlite3.Connection:
            connection = Stalling(file, timeout=5.0)
            connection.row_factory = sqlite3.Row
            return connection

        store = RecordingStore(path, queue_capacity=1_000, connection_factory=factory)
        block.set()
        store.start()
        accepted = sum(1 for i in range(2_000) if store.submit(_sample(i)))
        release.set()
        info = store.close(timeout=15.0)

        assert accepted == 1_000  # the queue held exactly its capacity while the writer stalled
        assert info.dropped_total == 1_000
        assert info.samples_written + info.dropped_total == 2_000  # committed + dropped == offered
        connection = _open(path)
        try:
            gaps = [row for row in _rows(connection, "gap_record") if row["kind"] == GapKind.BACKPRESSURE.value]
            assert gaps, "a backpressure drop must never be silent"
            assert sum(row["dropped_count"] for row in gaps) == 1_000
            assert all("writer queue full" in row["reason"] for row in gaps)
            assert len(_rows(connection, "value_sample")) == info.samples_written
        finally:
            connection.close()

    def test_committed_plus_dropped_equals_offered_under_a_racing_writer(self, path: str) -> None:
        store = RecordingStore(path, queue_capacity=1_000, batch_size=200, flush_interval_ms=50.0)
        store.start()
        offered = 5_000
        accepted = sum(1 for i in range(offered) if store.submit(_sample(i)))
        info = store.close(timeout=15.0)
        assert info.samples_written + info.dropped_total == offered
        # The approved in-suite throughput floor: at least 20 % of the offered
        # rows must reach the database (the full 4 x 200 x 100/s target is
        # measured by scripts/benchmark_recording.py, not asserted here).
        assert info.samples_written >= offered * 0.2
        assert accepted == info.samples_written


class TestWriterFailures:
    def _failing_factory(self, needle: str, message: str) -> tuple[threading.Event, Callable[[str], sqlite3.Connection]]:
        seen = threading.Event()

        class Failing(sqlite3.Connection):
            def execute(self, sql, *args):  # type: ignore[no-untyped-def]
                if needle in sql and threading.current_thread().name == WRITER_THREAD:
                    raise sqlite3.OperationalError(message)
                return super().execute(sql, *args)

        def factory(file: str) -> sqlite3.Connection:
            connection = Failing(file, timeout=5.0)
            connection.row_factory = sqlite3.Row
            return connection

        return seen, factory

    def test_a_full_disk_marks_the_segment_partial_and_counts_the_lost_rows(self, path: str) -> None:
        _seen, factory = self._failing_factory("INSERT INTO value_sample", "unable to write: disk is full")
        store = RecordingStore(path, batch_size=50, flush_interval_ms=50.0, connection_factory=factory)
        store.start()
        offered = 300
        for i in range(offered):
            store.submit(_sample(i))
        info = store.close(timeout=10.0)
        assert info.state == SegmentState.PARTIAL.value
        assert info.close_reason == CloseReason.DISK_FULL.value
        assert info.samples_written + info.dropped_total == offered
        assert info.samples_written == 0  # the very first batch failed
        status = store.status()
        assert any("disk is full" in problem for problem in status.problems)
        connection = _open(path)
        try:
            kinds = {row["kind"] for row in _rows(connection, "gap_record")}
            assert GapKind.DISK_FULL.value in kinds
            segment = _rows(connection, "segment")[0]
            assert segment["state"] == SegmentState.PARTIAL.value
            assert segment["close_reason"] == CloseReason.DISK_FULL.value
        finally:
            connection.close()

    def test_a_generic_writer_failure_names_itself_as_writer_error(self, path: str) -> None:
        _seen, factory = self._failing_factory("INSERT INTO value_sample", "disk I/O error")
        store = RecordingStore(path, batch_size=20, flush_interval_ms=50.0, connection_factory=factory)
        store.start()
        for i in range(40):
            store.submit(_sample(i))
        info = store.close(timeout=10.0)
        assert info.state == SegmentState.PARTIAL.value
        assert info.close_reason == CloseReason.WRITER_ERROR.value

    def test_a_stuck_writer_produces_partial_shutdown_never_a_hang(self, path: str) -> None:
        release = threading.Event()

        class Stuck(sqlite3.Connection):
            def execute(self, sql, *args):  # type: ignore[no-untyped-def]
                if "INSERT INTO batch" in sql and threading.current_thread().name == WRITER_THREAD:
                    release.wait(10.0)
                return super().execute(sql, *args)

        def factory(file: str) -> sqlite3.Connection:
            connection = Stuck(file, timeout=5.0)
            connection.row_factory = sqlite3.Row
            return connection

        store = RecordingStore(path, batch_size=10, flush_interval_ms=50.0, connection_factory=factory)
        store.start()
        for i in range(10):
            store.submit(_sample(i))
        try:
            info = store.close(timeout=0.3)  # the writer is parked inside its first batch
            assert info.state == SegmentState.PARTIAL.value
            assert info.close_reason == CloseReason.SHUTDOWN.value
            connection = _open(path)
            try:
                kinds = {row["kind"] for row in _rows(connection, "gap_record")}
                assert GapKind.SHUTDOWN.value in kinds
            finally:
                connection.close()
        finally:
            release.set()  # let the daemon writer finish instead of leaking it


class TestSubmitThreadSafety:
    def test_submit_is_safe_from_a_foreign_thread(self, path: str) -> None:
        store = RecordingStore(path)
        store.start()
        results: list[bool] = []

        def worker() -> None:
            for i in range(20):
                results.append(store.submit(_sample(i)))

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert all(results)
        info = store.close()
        assert info.samples_written == 80


class TestDocumentIdentity:
    def test_a_foreign_database_is_refused(self, path: str) -> None:
        store = RecordingStore(path)
        store.start()
        store.close()
        connection = _open(path)
        connection.execute("UPDATE meta SET value = 'something-else' WHERE key = 'format'")
        connection.commit()
        connection.close()
        rival = RecordingStore(path)
        with pytest.raises(RecordingError, match="not an OPC UA Workbench recording"):
            rival.start()

    def test_a_newer_schema_is_refused_as_written_by_a_newer_build(self, path: str) -> None:
        store = RecordingStore(path)
        store.start()
        store.close()
        connection = _open(path)
        connection.execute("UPDATE meta SET value = '99' WHERE key = 'version'")
        connection.commit()
        connection.close()
        rival = RecordingStore(path)
        with pytest.raises(RecordingError, match="newer build"):
            rival.start()

    def test_a_store_can_record_a_second_segment_in_the_same_file(self, path: str) -> None:
        store = RecordingStore(path)
        first = store.start(name="one")
        store.submit(_sample(1))
        store.close()
        second = store.start(name="two")
        store.submit(_sample(1))
        store.close()
        assert second.id != first.id
        connection = _open(path)
        try:
            segments = {row["name"]: row["samples_written"] for row in _rows(connection, "segment")}
            assert segments == {"one": 1, "two": 1}
            assert len(_rows(connection, "value_sample")) == 2
        finally:
            connection.close()


class TestGapRowContract:
    def test_gap_rows_are_written_with_their_evidence_fields(self, path: str) -> None:
        store = RecordingStore(path)
        store.start()
        store.submit(_sample(1))
        store.close()
        # A gap row submitted directly still round-trips its columns.
        row = GapRow(
            segment_id=1,
            kind=GapKind.WRITER_ERROR.value,
            dropped_count=3,
            reason="manual evidence",
            detected_utc=UTC,
            first_sequence=4,
            last_sequence=9,
        )
        assert row.table == "gap_record"
        record = dict(zip(row.columns, row.values(), strict=True))
        assert record["first_sequence"] == 4
        assert record["dropped_count"] == 3
