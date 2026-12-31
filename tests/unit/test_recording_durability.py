"""Recording durability: a killed process, a full disk and a wedged writer.

These are the failure states the design promises to report rather than hide:
committed batches survive a process that was killed without closing, a write
that fails stops the writer with a named reason instead of letting the thread
die silently, and a closing application never hangs on the writer.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

from opcua_workbench.recording import (
    RecordingStore,
    ValueRow,
    check_document,
    row_counts,
)
from opcua_workbench.recording import store as store_module
from opcua_workbench.recording.schema import open_readonly

REPO_ROOT = Path(__file__).resolve().parents[2]


def _value(index: int) -> ValueRow:
    return ValueRow(
        session="s1",
        node_id="ns=2;s=Temperature",
        value_text=f"{index}.0",
        received_ns=index,
    )


def _wait_until(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class _ProxyConnection:
    """A connection proxy that delegates everything it is not told to break."""

    def __init__(self, real: sqlite3.Connection) -> None:
        self._real = real

    def execute(self, sql: str, *args: object):
        return self._real.execute(sql, *args)

    def executemany(self, sql: str, rows):
        return self._real.executemany(sql, rows)

    def close(self) -> None:
        self._real.close()

    def __getattr__(self, name: str):
        return getattr(self._real, name)


class _DiskFullConnection(_ProxyConnection):
    """Fails every ``COMMIT`` (the write the disk cannot take) and nothing else."""

    def __init__(self, real: sqlite3.Connection) -> None:
        super().__init__(real)
        self.refusals = 0

    def execute(self, sql: str, *args: object):
        if "COMMIT" in sql:
            self.refusals += 1
            raise sqlite3.OperationalError("database or disk is full")
        return super().execute(sql, *args)


class _SecondBatchConnection(_ProxyConnection):
    """Lets the first batch commit and refuses to start the second one."""

    def __init__(self, real: sqlite3.Connection) -> None:
        super().__init__(real)
        self.begins = 0

    def execute(self, sql: str, *args: object):
        if "BEGIN IMMEDIATE" in sql:
            self.begins += 1
            if self.begins >= 2:
                raise sqlite3.OperationalError("disk I/O error")
        return super().execute(sql, *args)


class _WedgedConnection(_ProxyConnection):
    """Blocks inside a write until the test releases it."""

    def __init__(self, real: sqlite3.Connection) -> None:
        super().__init__(real)
        self.waiting = threading.Event()
        self.release = threading.Event()

    def execute(self, sql: str, *args: object):
        if "BEGIN IMMEDIATE" in sql:
            self.waiting.set()
            self.release.wait(timeout=30.0)
        return super().execute(sql, *args)


def test_a_healthy_store_reports_no_failure(tmp_path) -> None:
    store = RecordingStore(tmp_path / "healthy.db", batch_size=2, flush_interval_s=0.01)
    store.start()
    try:
        for index in range(3):
            assert store.offer(_value(index))
        assert store.flush(timeout=10.0)
        stats = store.stats()
        assert stats.failed is False
        assert stats.failure == ""
        assert stats.committed + stats.dropped == stats.offered == 3
        assert store.running is True
    finally:
        store.close()
    assert store.running is False
    assert store.stats().failed is False


def test_a_killed_process_leaves_only_complete_batches(tmp_path) -> None:
    path = tmp_path / "killed.db"
    code = textwrap.dedent(
        f"""
        import os
        import time
        from opcua_workbench.recording import RecordingStore, ValueRow

        store = RecordingStore({str(path)!r}, batch_size=5, flush_interval_s=0.01)
        store.start()
        deadline = time.monotonic() + 60.0
        index = 0
        while store.stats().batches < 3 and time.monotonic() < deadline:
            offered = store.offer(
                ValueRow(
                    session="s1",
                    node_id="ns=2;s=Temperature",
                    value_text=str(index),
                    received_ns=index,
                )
            )
            index += 1
            if not offered:
                # Backpressure: let the writer commit instead of busy-dropping.
                time.sleep(0.001)
        if store.stats().batches >= 3:
            # Die without close(): no final flush, no orderly shutdown.
            os._exit(0)
        os._exit(2)
        """
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, (
        f"the child exited {completed.returncode} before three batches committed: "
        f"{completed.stderr or completed.stdout}"
    )
    assert path.is_file(), "the killed process left no recording"

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        batches = connection.execute("SELECT id, rows FROM batches ORDER BY id").fetchall()
        assert len(batches) >= 3
        for batch_id, rows in batches:
            stored = int(
                connection.execute(
                    "SELECT COUNT(*) FROM value_samples WHERE batch_id = ?", (batch_id,)
                ).fetchone()[0]
            )
            assert rows == stored, f"batch {batch_id} claims {rows} rows and holds {stored}"
        orphans = int(
            connection.execute(
                "SELECT COUNT(*) FROM value_samples v LEFT JOIN batches b ON b.id = v.batch_id"
                " WHERE b.id IS NULL"
            ).fetchone()[0]
        )
        assert orphans == 0, "a row survived without its batch: a partial transaction was kept"
    finally:
        connection.close()

    # The file is still a recording this build reads, through the read-only path.
    reader = open_readonly(path)
    try:
        assert check_document(reader) == ("opcua-workbench-recording", 1)
    finally:
        reader.close()
    counts = row_counts(path)
    assert counts["batches"] >= 3
    assert counts["value_samples"] > 0


def test_a_disk_full_write_stops_the_writer_and_names_the_reason(tmp_path, monkeypatch) -> None:
    path = tmp_path / "full.db"
    real_connect = store_module.connect
    proxies: list[_DiskFullConnection] = []

    def connect_through_proxy(target):
        proxies.append(_DiskFullConnection(real_connect(target)))
        return proxies[0]

    monkeypatch.setattr(store_module, "connect", connect_through_proxy)
    store = RecordingStore(path, batch_size=2, flush_interval_s=0.01)
    store.start()
    try:
        for index in range(6):
            store.offer(_value(index))
        assert store.flush(timeout=10.0) is False, "a failed write must not look flushed"
        assert _wait_until(lambda: not store.running)
        stats = store.stats()
        assert stats.failed is True
        assert "database or disk is full" in stats.failure
        assert stats.committed == 0
        assert stats.batches == 0
        assert stats.committed + stats.dropped == stats.offered == 6
        assert proxies[0].refusals >= 1

        # A row offered after the failure is refused and counted, never queued.
        assert store.offer(_value(99)) is False
        after = store.stats()
        assert after.offered == 7 and after.dropped == 7
        assert after.committed + after.dropped == after.offered

        # Closing a failed store is immediate and keeps the state.
        started = time.monotonic()
        store.close(timeout=5.0)
        assert time.monotonic() - started < 5.0
        assert store.running is False
        assert store.stats().failed is True
        assert "database or disk is full" in store.stats().failure
    finally:
        store.close(timeout=5.0)

    # The failed batch was rolled back; the file is still a valid, empty recording.
    counts = row_counts(path)
    assert counts["batches"] == 0
    assert counts["value_samples"] == 0
    reader = open_readonly(path)
    try:
        assert check_document(reader) == ("opcua-workbench-recording", 1)
    finally:
        reader.close()


def test_a_write_failure_keeps_what_was_committed_before_it(tmp_path, monkeypatch) -> None:
    path = tmp_path / "half.db"
    real_connect = store_module.connect
    monkeypatch.setattr(
        store_module, "connect", lambda target: _SecondBatchConnection(real_connect(target))
    )
    store = RecordingStore(path, batch_size=1, flush_interval_s=0.01)
    store.start()
    try:
        assert store.offer(_value(1))
        assert _wait_until(lambda: store.stats().committed == 1)
        assert store.offer(_value(2))
        assert store.offer(_value(3))
        assert store.flush(timeout=10.0) is False
        assert _wait_until(lambda: not store.running)
        stats = store.stats()
        assert stats.failed is True
        assert "disk I/O error" in stats.failure
        assert stats.committed == 1
        assert stats.committed + stats.dropped == stats.offered == 3
    finally:
        store.close(timeout=5.0)

    counts = row_counts(path)
    assert counts["batches"] == 1
    assert counts["value_samples"] == 1


def test_closing_a_wedged_writer_returns_instead_of_hanging(tmp_path, monkeypatch) -> None:
    path = tmp_path / "wedged.db"
    real_connect = store_module.connect
    proxies: list[_WedgedConnection] = []

    def connect_through_proxy(target):
        proxies.append(_WedgedConnection(real_connect(target)))
        return proxies[0]

    monkeypatch.setattr(store_module, "connect", connect_through_proxy)
    store = RecordingStore(path, batch_size=1, flush_interval_s=0.01)
    store.start()
    try:
        assert store.offer(_value(1))
        assert _wait_until(lambda: bool(proxies) and proxies[0].waiting.is_set()), (
            "the writer never reached the blocked write"
        )
        started = time.monotonic()
        store.close(timeout=0.5)
        assert time.monotonic() - started < 5.0, "close must not hang on a blocked disk write"
        assert store.running is False, "a closing store accepts no more rows"
        assert store.offer(_value(2)) is False
    finally:
        if proxies:
            proxies[0].release.set()
        store.close(timeout=5.0)
    stats = store.stats()
    assert stats.failed is False, "a slow disk is not a failed one"
    assert stats.committed == 1
    assert stats.committed + stats.dropped == stats.offered == 2
