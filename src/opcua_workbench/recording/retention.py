"""Opt-in retention for recording files: delete a segment, prune by age or size.

Retention is **manual by default**: :func:`prune` with ``enabled=False`` (the
default, and the shipped setting) returns without opening the file for writing
at all — the settings gate is structural, not cosmetic, and a test proves the
file's mtime cannot move while it is disabled.

When enabled, only segments that already stopped (``closed`` or ``partial``)
are eligible: a segment a live store still owns is never deleted from under it,
and the age clock runs from the stop time when there is one. Deleting removes
the segment's rows and its streams, batches and segment row in one transaction,
then checkpoints and ``VACUUM``s so the reported ``freed_bytes`` are bytes the
file actually gave back — never an estimate.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from ..defaults import (
    DEFAULT_RECORDING_MAX_AGE_DAYS,
    DEFAULT_RECORDING_MAX_TOTAL_MEGABYTES,
    MAX_RECORDING_MAX_AGE_DAYS,
    MAX_RECORDING_MAX_TOTAL_MEGABYTES,
)
from ..errors import RecordingError, RecordingFormatError
from ..models.common import utc_now
from ..models.recording import SegmentState
from .query import _check_identity

#: Tables holding a segment's rows, children first, then the segment itself.
_SEGMENT_TABLES: tuple[str, ...] = (
    "value_sample",
    "event_record",
    "connection_record",
    "audit_record",
    "gap_record",
    "stream",
    "batch",
    "segment",
)

#: States a segment must have reached before retention may remove it.
_ELIGIBLE_STATES = (SegmentState.CLOSED.value, SegmentState.PARTIAL.value)


@dataclass(slots=True)
class PruneReport:
    """What a retention pass did, in segment ids and bytes actually freed."""

    deleted: list[int] = field(default_factory=list)
    kept: list[int] = field(default_factory=list)
    freed_bytes: int = 0
    reason: str = ""
    problems: list[str] = field(default_factory=list)

    def summary_text(self) -> str:
        parts = [f"{len(self.deleted)} segment(s) deleted", f"{len(self.kept)} kept"]
        parts.append(f"{self.freed_bytes} bytes freed")
        text = "; ".join(parts)
        if self.reason:
            text = f"{text}. {self.reason}"
        if self.problems:
            text = f"{text} Problems: {'; '.join(self.problems)}"
        return text


def _rw_connection(path: str | os.PathLike[str]) -> sqlite3.Connection:
    if not os.path.exists(str(path)):
        raise RecordingFormatError(f"{path} does not exist.")
    try:
        connection = sqlite3.connect(str(path), timeout=5.0)
    except sqlite3.Error as error:
        raise RecordingFormatError(f"{path} could not be opened: {error}") from error
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _check_meta(connection: sqlite3.Connection, path: str | os.PathLike[str]) -> None:
    try:
        meta = {str(row["key"]): str(row["value"]) for row in connection.execute("SELECT key, value FROM meta")}
    except sqlite3.Error as error:
        raise RecordingFormatError(f"{path} is not an OPC UA Workbench recording: {error}") from error
    _check_identity(meta, path)


def _segment_rows(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT id, state, started_utc, stopped_utc FROM segment ORDER BY id"
    ).fetchall()


def _reference_time(row: sqlite3.Row) -> datetime | None:
    text = row["stopped_utc"] or row["started_utc"]
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def _delete_one(connection: sqlite3.Connection, segment_id: int) -> int:
    """Delete one segment's rows in one transaction; return the rows removed."""
    removed = 0
    try:
        connection.execute("BEGIN IMMEDIATE")
        for table in _SEGMENT_TABLES:
            where = "id = ?" if table == "segment" else "segment_id = ?"
            cursor = connection.execute(f"DELETE FROM {table} WHERE {where}", (segment_id,))  # noqa: S608
            removed += cursor.rowcount if cursor.rowcount > 0 else 0
        connection.commit()
    except sqlite3.Error:
        connection.rollback()
        raise
    return removed


def _reclaim(connection: sqlite3.Connection, path: str) -> int:
    """VACUUM and checkpoint; return the bytes the file actually gave back.

    The order matters: ``VACUUM`` runs outside any transaction (pysqlite opens
    one only for DML) and rewrites the database *into the WAL*, so the
    ``wal_checkpoint(TRUNCATE)`` has to run **after** it — only then has the
    main file shrunk and the reported bytes are real, never an estimate. A
    refused VACUUM reports ``0`` freed bytes rather than a false claim.
    """
    before = os.path.getsize(path)
    try:
        connection.execute("VACUUM")
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        return 0
    return max(0, before - os.path.getsize(path))


def delete_segment(path: str | os.PathLike[str], segment_id: int) -> PruneReport:
    """Delete one stopped segment and its rows; refuse to touch a live one."""
    target = str(Path(path))
    connection = _rw_connection(target)
    try:
        _check_meta(connection, target)
        row = connection.execute("SELECT id, state FROM segment WHERE id = ?", (segment_id,)).fetchone()
        if row is None:
            raise RecordingError(f"Segment {segment_id} does not exist in {target}.")
        if str(row["state"]) not in _ELIGIBLE_STATES:
            raise RecordingError(
                f"Segment {segment_id} is still {row['state']}; stop the recording before deleting it."
            )
        _delete_one(connection, segment_id)
        freed = _reclaim(connection, target)
        return PruneReport(
            deleted=[segment_id],
            kept=[int(r["id"]) for r in _segment_rows(connection)],
            freed_bytes=freed,
            reason=f"segment {segment_id} deleted on request",
        )
    finally:
        connection.close()


def prune(
    path: str | os.PathLike[str],
    *,
    enabled: bool = False,
    max_age_days: int = DEFAULT_RECORDING_MAX_AGE_DAYS,
    max_total_megabytes: int = DEFAULT_RECORDING_MAX_TOTAL_MEGABYTES,
    now: datetime | None = None,
) -> PruneReport:
    """Apply the age and size budget to one recording file — only when enabled.

    ``enabled=False`` (the default) returns immediately without opening the
    file for writing: nothing is read, nothing is touched. When enabled,
    segments older than ``max_age_days`` (measured from their stop time) are
    deleted first, then the oldest remaining stopped segments until the file
    fits into ``max_total_megabytes``. A segment that is still recording is
    never eligible, and every deleted id and freed byte is reported.
    """
    if not enabled:
        return PruneReport(
            reason="retention is disabled; the recording file was not opened for writing",
        )
    target = str(Path(path))
    days = max(1, min(int(max_age_days), MAX_RECORDING_MAX_AGE_DAYS))
    budget = max(1, min(int(max_total_megabytes), MAX_RECORDING_MAX_TOTAL_MEGABYTES)) * 1024 * 1024
    connection = _rw_connection(target)
    problems: list[str] = []
    deleted: list[int] = []
    try:
        _check_meta(connection, target)
        cutoff = (now or utc_now()) - timedelta(days=days)

        def stopped_rows() -> list[sqlite3.Row]:
            return [row for row in _segment_rows(connection) if str(row["state"]) in _ELIGIBLE_STATES]

        # Age pass: every stopped segment whose reference time predates the cutoff.
        for row in stopped_rows():
            reference = _reference_time(row)
            if reference is not None and reference < cutoff:
                try:
                    _delete_one(connection, int(row["id"]))
                    deleted.append(int(row["id"]))
                except sqlite3.Error as error:
                    problems.append(f"segment {row['id']} could not be deleted: {error}")
        if deleted:
            _reclaim(connection, target)

        # Size pass: oldest stopped segments first, reclaiming after each
        # delete so the budget check sees the size the file actually has.
        while os.path.getsize(target) > budget:
            candidates = [row for row in stopped_rows() if int(row["id"]) not in deleted]
            if not candidates:
                break
            oldest = min(candidates, key=lambda row: str(row["started_utc"]))
            try:
                _delete_one(connection, int(oldest["id"]))
                deleted.append(int(oldest["id"]))
                _reclaim(connection, target)
            except sqlite3.Error as error:
                problems.append(f"segment {oldest['id']} could not be deleted: {error}")
                break

        freed = _reclaim(connection, target)
        kept = [int(row["id"]) for row in _segment_rows(connection)]
        reason = (
            f"retention kept every segment (age limit {days} day(s), size limit"
            f" {max_total_megabytes} MiB)"
            if not deleted
            else f"retention deleted {len(deleted)} stopped segment(s) (age limit {days} day(s),"
            f" size limit {max_total_megabytes} MiB)"
        )
        return PruneReport(deleted=deleted, kept=kept, freed_bytes=freed, reason=reason, problems=problems)
    finally:
        connection.close()


__all__ = ["PruneReport", "delete_segment", "prune"]
