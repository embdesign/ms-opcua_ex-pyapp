"""Durability and failure honesty for the recording store (Phase 4, Increment 2).

These tests kill a **real process** that is actively recording and prove what
survives:

* ``SIGKILL`` after committed batches → the file reopens read-only, every
  committed row carries its ``batch`` witness, every witness's declared counts
  match the rows it committed, and the killed segment honestly stays
  ``recording`` (never falsely ``closed``);
* a clean close → ``closed`` with a stop time and a checkpointed WAL;
* a writer that cannot drain → ``partial`` with a named reason, never a hang.

The proof never claims a row count the killed process promised: it checks
*consistency* (witness ↔ rows ↔ streams), which is what WAL + one writer thread
+ transactional batches actually guarantee for a process kill. No power-loss,
lossless or encryption-at-rest claim is made or tested anywhere.

The recording side runs in a subprocess (``tests/support_recording.py``)
because the durability claim is about a process boundary, not a thread.
"""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from opcua_workbench.models.recording import CloseReason, SegmentState
from opcua_workbench.recording import RecordingStore
from opcua_workbench.recording.records import ValueSampleRow
from tests.support_recording import RecordingProofError, verify_recording_file, wait_for_committed

pytestmark = pytest.mark.integration

_ROOT = Path(__file__).resolve().parents[1]
DRIVER = str(_ROOT / "support_recording.py")


def _driver(db: str, *, rows: int, batch_size: int, flush_ms: float, mode: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            DRIVER,
            "--db",
            db,
            "--rows",
            str(rows),
            "--batch-size",
            str(batch_size),
            "--flush-ms",
            str(flush_ms),
            "--mode",
            mode,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _wait_ready(process: subprocess.Popen[str], timeout: float = 30.0) -> None:
    assert process.stdout is not None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = process.stdout.readline()
        if not line:
            code = process.poll()
            if code is not None:
                raise AssertionError(f"driver exited early with {code}")
            time.sleep(0.05)
            continue
        if line.strip() == "READY":
            return
    raise AssertionError("driver never reported READY")


def _segment_row(db: str) -> sqlite3.Row:
    connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10.0)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute("SELECT * FROM segment").fetchone()
    finally:
        connection.close()


def test_sigkill_after_committed_batches_keeps_the_witness_consistent(tmp_path: Path) -> None:
    db = str(tmp_path / "killed.db")
    rows, batch_size = 400, 20
    process = _driver(db, rows=rows, batch_size=batch_size, flush_ms=50.0, mode="hold")
    try:
        _wait_ready(process)
        # Wait until at least a few batches are committed, then kill the process
        # with no chance to flush: the queue tail is lost, the committed batches
        # must not be.
        assert wait_for_committed(db, "batch", 3, timeout=30.0), "no batch ever committed"
        committed_before = wait_for_committed(db, "value_sample", 1, timeout=5.0)
        assert committed_before
        os.kill(process.pid, signal.SIGKILL)
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()

    counts = verify_recording_file(db)  # raises RecordingProofError on any witness break
    assert counts["batch"] >= 3
    assert counts["value_sample"] > 0
    # The killed segment must never read as a clean close: no stop time, no
    # closed state. The rows the killed process had not yet committed are gone,
    # and nothing here claims they were kept.
    segment = _segment_row(db)
    assert segment["state"] == SegmentState.RECORDING.value
    assert segment["stopped_utc"] is None
    assert segment["close_reason"] == ""


def test_sigkill_mid_transaction_never_exposes_a_partial_batch(tmp_path: Path) -> None:
    """Kill repeatedly at different moments; the witness must hold every time.

    A batch is one ``BEGIN IMMEDIATE`` transaction, so a kill between the row
    INSERTs and the commit must leave either the whole batch or none of it.
    """
    for attempt in range(3):
        db = str(tmp_path / f"mid-{attempt}.db")
        process = _driver(db, rows=600, batch_size=25, flush_ms=20.0, mode="hold")
        try:
            _wait_ready(process)
            # Kill at a spread of moments: immediately, after one batch, after several.
            if attempt:
                wait_for_committed(db, "batch", attempt + 1, timeout=30.0)
            os.kill(process.pid, signal.SIGKILL)
            process.wait(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
        try:
            verify_recording_file(db)
        except RecordingProofError as error:  # pragma: no cover - the failure IS the finding
            pytest.fail(f"attempt {attempt}: {error}")


def test_clean_close_marks_closed_with_a_stop_time_and_checkpoints(tmp_path: Path) -> None:
    db = str(tmp_path / "clean.db")
    process = _driver(db, rows=300, batch_size=50, flush_ms=50.0, mode="clean")
    out, _ = process.communicate(timeout=60)
    assert "CLOSED closed 300" in out
    counts = verify_recording_file(db)
    assert counts["value_sample"] == 300
    segment = _segment_row(db)
    assert segment["state"] == SegmentState.CLOSED.value
    assert segment["stopped_utc"]
    assert segment["close_reason"] == CloseReason.OPERATOR.value
    # The WAL was checkpointed away on the clean close.
    wal = Path(db + "-wal")
    assert not wal.exists() or wal.stat().st_size == 0


def test_a_killed_recording_reopens_and_reads_back_exactly_the_committed_rows(tmp_path: Path) -> None:
    """What a reader sees after a kill equals what the witness says was committed."""
    db = str(tmp_path / "reopen.db")
    process = _driver(db, rows=500, batch_size=50, flush_ms=50.0, mode="hold")
    try:
        _wait_ready(process)
        assert wait_for_committed(db, "value_sample", 100, timeout=30.0)
        os.kill(process.pid, signal.SIGKILL)
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()

    connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10.0)
    connection.row_factory = sqlite3.Row
    try:
        declared = connection.execute("SELECT COALESCE(SUM(rows), 0) FROM batch").fetchone()[0]
        actual = connection.execute("SELECT COUNT(*) FROM value_sample").fetchone()[0]
        # Every committed row belongs to a witness; the witness total equals the
        # rows that reference a batch. (Gap rows can add to batch.rows, so the
        # value rows alone cannot exceed the declared total.)
        referenced = connection.execute(
            "SELECT COUNT(*) FROM value_sample WHERE batch_id IN (SELECT id FROM batch)"
        ).fetchone()[0]
        assert actual == referenced
        assert actual <= declared
        assert actual > 0
        # No orphan: a row whose batch vanished is a witness break.
        orphans = connection.execute(
            "SELECT COUNT(*) FROM value_sample WHERE batch_id NOT IN (SELECT id FROM batch)"
        ).fetchone()[0]
        assert orphans == 0
    finally:
        connection.close()


def test_a_live_recording_drains_and_closes_within_the_close_timeout(tmp_path: Path) -> None:
    """A healthy writer under a real recording closes cleanly and promptly.

    The stuck-writer and disk-full paths are proven in the unit suite with an
    injected connection; this proves the same close contract holds for a store
    driven through a live recording run.
    """
    db = str(tmp_path / "healthy.db")
    store = RecordingStore(str(db), batch_size=10, flush_interval_ms=50.0)
    store.start()
    for i in range(10):
        store.submit(
            ValueSampleRow(
                segment_id=0,
                sequence=i,
                node_id="ns=2;s=X",
                status="Good",
                value_text=str(i),
                received_utc="2026-01-01T00:00:00Z",
            )
        )
    started = time.monotonic()
    info = store.close(timeout=5.0)
    assert time.monotonic() - started < 5.0
    assert info.state == SegmentState.CLOSED.value  # a healthy writer drains and closes
    assert info.samples_written == 10
    verify_recording_file(db)
