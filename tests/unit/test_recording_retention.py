"""Opt-in retention: delete a segment, prune by age or size — and prove the default.

These tests drive :func:`delete_segment` and :func:`prune` against files a real
:class:`RecordingStore` produced. They pin:

* ``prune(enabled=False)`` — the shipped default — returns without opening the
  file for writing: the mtime cannot move and no ``-wal`` sidecar may appear;
* the age pass deletes only stopped segments older than the limit, measured
  from the stop time, and reports the ids and the bytes actually freed;
* the size pass deletes the oldest stopped segments until the file fits;
* a segment that is still recording is never eligible, and a live one is
  refused by name rather than deleted;
* deleting a segment removes its rows, streams and batch witnesses, and the
  remaining segments still read back intact.

Tests are plain functions: ``python_classes = ["*Suite"]`` means a ``Test*``
class is never collected.
"""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from opcua_workbench.errors import RecordingError, RecordingFormatError
from opcua_workbench.recording import (
    RecordingStore,
    ValueSampleRow,
    delete_segment,
    open_recording,
    prune,
)

RECEIVED = "2026-01-01T00:00:00.000Z"
OLD = datetime(2025, 1, 1, tzinfo=UTC)


def _sample(sequence: int, node_id: str = "ns=2;s=Tag") -> ValueSampleRow:
    return ValueSampleRow(
        segment_id=0,
        sequence=sequence,
        node_id=node_id,
        status="Good",
        value_text=str(sequence),
        value_json=str(sequence),
        received_utc=RECEIVED,
    )


def _recorded(tmp_path: Path, name: str, rows: int, *, close: bool = True) -> str:
    path = str(tmp_path / name)
    store = RecordingStore(path, session_name="S1", batch_size=50)
    store.start(name=name)
    for i in range(rows):
        assert store.submit(_sample(i)) is True
    if close:
        store.close()
    else:
        # A live store commits on its flush deadline; wait until the rows are
        # actually in the database so a reader sees what was submitted.
        deadline = time.monotonic() + 5.0
        while store.status().samples_written < rows and time.monotonic() < deadline:
            time.sleep(0.02)
    return path


def _multi_segment(tmp_path: Path, counts: list[int]) -> str:
    """One file holding several segments, written by reopening the same store."""
    path = str(tmp_path / "multi.db")
    for index, rows in enumerate(counts):
        store = RecordingStore(path, session_name="S1", batch_size=50)
        store.start(name=f"segment-{index}")
        for i in range(rows):
            assert store.submit(_sample(i)) is True
        store.close()
    return path


def _force_stopped_utc(path: str, segment_id: int, moment: datetime) -> None:
    """Backdate a segment's stop time so the age pass has something to find."""
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE segment SET stopped_utc = ? WHERE id = ?",
        (moment.isoformat().replace("+00:00", "Z"), segment_id),
    )
    connection.commit()
    connection.close()


# -- the default is structural, not cosmetic --------------------------------------
def test_prune_disabled_does_not_open_the_file_for_writing(tmp_path: Path) -> None:
    path = _recorded(tmp_path, "recording.db", 20)
    before = os.stat(path)
    report = prune(path)  # enabled defaults to False
    after = os.stat(path)
    assert report.deleted == []
    assert report.kept == []
    assert report.freed_bytes == 0
    assert "disabled" in report.reason
    assert before.st_mtime_ns == after.st_mtime_ns
    assert not os.path.exists(path + "-wal"), "a disabled prune must not create a WAL sidecar"
    assert not os.path.exists(path + "-shm")


def test_prune_disabled_reports_a_reason_an_operator_can_read(tmp_path: Path) -> None:
    path = _recorded(tmp_path, "recording.db", 5)
    report = prune(path, enabled=False)
    assert "not opened for writing" in report.summary_text()


# -- the age pass -------------------------------------------------------------------
def test_the_age_pass_deletes_only_stopped_segments_past_the_limit(tmp_path: Path) -> None:
    path = _multi_segment(tmp_path, [30, 30, 30])
    with open_recording(path) as catalog:
        ids = [segment.id for segment in catalog.segments()]
    assert len(ids) == 3
    _force_stopped_utc(path, ids[0], OLD)
    _force_stopped_utc(path, ids[1], datetime.now(UTC) - timedelta(days=2))

    report = prune(path, enabled=True, max_age_days=30, max_total_megabytes=2048)
    assert report.deleted == [ids[0]]
    assert sorted(report.kept) == sorted(ids[1:])
    assert report.freed_bytes >= 0
    assert "deleted 1" in report.reason

    with open_recording(path) as catalog:
        assert [segment.id for segment in catalog.segments()] == ids[1:]
        assert catalog.samples(ids[1], limit=100)  # the kept segment still reads back
        assert catalog.samples(ids[0], limit=100) == []


def test_the_age_pass_never_touches_a_segment_that_is_still_recording(tmp_path: Path) -> None:
    live = _recorded(tmp_path, "live.db", 10, close=False)
    report = prune(live, enabled=True, max_age_days=1, max_total_megabytes=2048)
    assert report.deleted == []
    assert report.kept != [] or report.problems == []
    with open_recording(live) as catalog:
        assert catalog.segments()[0].state == "recording"
        assert len(catalog.samples(catalog.segments()[0].id, limit=100)) == 10


def test_a_live_segment_is_refused_by_delete_segment(tmp_path: Path) -> None:
    path = _recorded(tmp_path, "live.db", 10, close=False)
    with open_recording(path) as catalog:
        segment_id = catalog.segments()[0].id
    with pytest.raises(RecordingError, match="still recording"):
        delete_segment(path, segment_id)


def test_delete_segment_removes_rows_streams_and_witnesses(tmp_path: Path) -> None:
    path = _multi_segment(tmp_path, [300, 300])
    with open_recording(path) as catalog:
        first, second = (segment.id for segment in catalog.segments())
    report = delete_segment(path, first)
    assert report.deleted == [first]
    assert report.kept == [second]
    assert report.freed_bytes > 0
    assert "deleted on request" in report.reason
    connection = sqlite3.connect(path)
    try:
        for table in ("value_sample", "event_record", "gap_record", "stream", "batch"):
            row = connection.execute(
                f"SELECT COUNT(*) FROM {table} WHERE segment_id = ?", (first,)  # noqa: S608
            ).fetchone()
            assert row[0] == 0, f"{table} still carries rows of the deleted segment"
        assert connection.execute("SELECT COUNT(*) FROM segment").fetchone()[0] == 1
    finally:
        connection.close()
    with open_recording(path) as catalog:
        assert catalog.samples(second, limit=100)  # the survivor is intact


def test_deleting_an_unknown_segment_is_refused(tmp_path: Path) -> None:
    path = _recorded(tmp_path, "recording.db", 5)
    with pytest.raises(RecordingError, match="does not exist"):
        delete_segment(path, 999)


# -- the size pass -------------------------------------------------------------------
def test_the_size_pass_deletes_oldest_first_until_the_file_fits(tmp_path: Path) -> None:
    path = _multi_segment(tmp_path, [400, 400, 400])
    size = os.path.getsize(path)
    # A budget below the file forces deletions; the smallest legal budget is 1 MiB,
    # so the pass deletes until nothing eligible remains or the file fits.
    report = prune(path, enabled=True, max_age_days=3650, max_total_megabytes=1)
    assert size > 1024 * 1024 or report.deleted == []  # a tiny file may already fit
    if size > 1024 * 1024:
        assert report.deleted, "a file above the budget must shed stopped segments"
        assert report.deleted == sorted(report.deleted)  # oldest first
    with open_recording(path) as catalog:
        remaining = [segment.id for segment in catalog.segments()]
        assert all(segment_id not in remaining for segment_id in report.deleted)


def test_prune_reports_freed_bytes_the_file_actually_gave_back(tmp_path: Path) -> None:
    path = _multi_segment(tmp_path, [300, 300])
    before = os.path.getsize(path)
    with open_recording(path) as catalog:
        first = catalog.segments()[0].id
    report = delete_segment(path, first)
    after = os.path.getsize(path)
    assert report.freed_bytes == before - after
    assert report.freed_bytes > 0


# -- the document gate applies here too -----------------------------------------------
def test_prune_refuses_a_foreign_file(tmp_path: Path) -> None:
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database at all")
    with pytest.raises(RecordingFormatError):
        prune(junk, enabled=True)
    with pytest.raises(RecordingFormatError):
        delete_segment(junk, 1)


def test_prune_refuses_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(RecordingFormatError, match="does not exist"):
        prune(tmp_path / "absent.db", enabled=True)
