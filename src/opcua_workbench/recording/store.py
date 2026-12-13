"""The one recording writer: a bounded queue in front of one SQLite thread.

``RecordingStore`` is the only owner of the recording database. It is pure —
stdlib ``sqlite3`` plus the models — so it is testable without Qt, without a
server and without asyncio, and it can never contact a device.

The contract the rest of the application relies on:

* ``submit()`` is callable from **any** thread, never blocks and never raises;
  a full queue drops the **newest** row and persists gap evidence, so a drop is
  never silent and never a lossless claim.
* One daemon thread commits rows in **transactional batches**: the rows and
  their ``batch`` witness row share one ``BEGIN IMMEDIATE``, so a reader can
  prove a committed batch is complete.
* A writer failure (disk full, I/O error) marks the segment ``partial`` with a
  named reason and a gap row; the store never retries silently and never
  re-raises into the notification path.
* ``close()`` flushes, checkpoints the WAL and reports the final state; a
  writer that will not drain produces ``partial``/``shutdown``, never a hang.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ..defaults import (
    DEFAULT_RECORDING_BATCH_SIZE,
    DEFAULT_RECORDING_FLUSH_INTERVAL_MS,
    DEFAULT_RECORDING_QUEUE_ITEMS,
    MAX_RECORDING_BATCH_SIZE,
    MAX_RECORDING_NAME_LENGTH,
    MAX_RECORDING_QUEUE_ITEMS,
    MIN_RECORDING_BATCH_SIZE,
    MIN_RECORDING_FLUSH_INTERVAL_MS,
    MIN_RECORDING_QUEUE_ITEMS,
    RECORDING_CLOSE_BUSY_TIMEOUT_MS,
)
from ..errors import RecordingError
from ..models.common import iso_utc, utc_now
from ..models.recording import RECORDING_FORMAT, CloseReason, GapKind, SegmentState
from .records import (
    EventRow,
    GapRow,
    RecordingRow,
    RecordingStatus,
    SegmentInfo,
    ValueSampleRow,
    redact_row,
)
from .schema import (
    DDL_STATEMENTS,
    META_FORMAT_KEY,
    META_VERSION_KEY,
    SCHEMA_VERSION,
    WRITER_PRAGMAS,
)

#: PRAGMAs applied on top of the writer set by the **close path** only: a writer
#: parked inside its own transaction holds the write lock, and shutdown must not
#: wait out the full writer busy timeout for it. A close-path write that still
#: cannot proceed names itself in ``status().problems``.
CLOSE_PRAGMAS: tuple[tuple[str, str], ...] = (("busy_timeout", str(RECORDING_CLOSE_BUSY_TIMEOUT_MS)),)

#: The sentinel that wakes the writer thread for a stop.
_STOP = object()

#: The samples INSERT, built once from the row's own column list so the two
#: can never drift apart. The writer's all-samples fast path uses it directly.
_SAMPLE_INSERT = (
    f"INSERT INTO value_sample ({', '.join(ValueSampleRow.columns)})"
    f" VALUES ({', '.join('?' for _ in ValueSampleRow.columns)})"
)

#: The only module allowed to open the writer connection (the fault-injection seam).
ConnectionFactory = Callable[[str], sqlite3.Connection]


def _default_connect(path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5.0)
    connection.row_factory = sqlite3.Row
    return connection


class RecordingStore:
    """One recording file, one writer thread, one bounded queue."""

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        session_name: str = "",
        endpoint_url: str = "",
        queue_capacity: int = DEFAULT_RECORDING_QUEUE_ITEMS,
        batch_size: int = DEFAULT_RECORDING_BATCH_SIZE,
        flush_interval_ms: float = DEFAULT_RECORDING_FLUSH_INTERVAL_MS,
        connection_factory: ConnectionFactory = _default_connect,
    ) -> None:
        # Constructing a store performs no I/O: no file, no thread, no connection.
        self._path = str(Path(path))
        self._session_name = session_name
        self._endpoint_url = endpoint_url
        self._queue_capacity = min(
            MAX_RECORDING_QUEUE_ITEMS, max(MIN_RECORDING_QUEUE_ITEMS, int(queue_capacity))
        )
        self._batch_size = min(MAX_RECORDING_BATCH_SIZE, max(MIN_RECORDING_BATCH_SIZE, int(batch_size)))
        self._flush_interval_s = max(
            MIN_RECORDING_FLUSH_INTERVAL_MS, float(flush_interval_ms)
        ) / 1000.0
        self._connect = connection_factory

        self._queue: queue.Queue[Any] = queue.Queue(maxsize=self._queue_capacity)
        self._thread: threading.Thread | None = None
        self._stop_requested = threading.Event()
        self._segment_id: int | None = None
        self._state = SegmentState.PARTIAL  # until start() proves otherwise
        self._close_reason = ""
        self._started_utc = ""
        self._stopped_utc = ""

        # Counters guarded by _counter_lock: submit() runs on any thread.
        self._counter_lock = threading.Lock()
        self._dropped_by_table: dict[str, int] = {}
        self._pending_gaps: dict[tuple[str, str], GapRow] = {}
        self._samples_written = 0
        self._events_written = 0
        self._writer_error = ""

    # -- introspection -----------------------------------------------------
    @property
    def path(self) -> str:
        return self._path

    def is_active(self) -> bool:
        """True while the writer thread is alive and no stop has been requested."""
        return self._thread is not None and self._thread.is_alive() and not self._stop_requested.is_set()

    def queue_depth(self) -> int:
        """Rows accepted but not yet committed — a cheap in-memory count.

        Unlike :meth:`status`, this opens no database connection, so a caller
        (or a throughput harness) can poll it without contaminating the write
        rate it is measuring.
        """
        return self._queue.qsize()

    def state(self) -> SegmentState:
        return self._state

    # -- lifecycle ---------------------------------------------------------
    def start(self, *, name: str = "", config: Mapping[str, Any] | None = None) -> SegmentInfo:
        """Create the database, open a segment and start the writer thread.

        A store that is already recording is refused rather than silently
        reused: one store owns one segment, so a second ``start()`` would fork
        the writer.
        """
        if self.is_active():
            raise RecordingError("This recording is already running; stop it before starting a new one.")
        self._stop_requested.clear()
        self._writer_error = ""
        self._close_reason = ""
        with self._counter_lock:
            self._dropped_by_table.clear()
            self._pending_gaps.clear()
            self._samples_written = 0
            self._events_written = 0
        # Drain anything left from a previous run so a restart never replays rows.
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass

        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._started_utc = iso_utc(utc_now()) or ""
        segment_name = (name or "").strip()[:MAX_RECORDING_NAME_LENGTH] or Path(self._path).stem
        connection = self._connect(self._path)
        try:
            _apply_pragmas(connection, WRITER_PRAGMAS)
            connection.executescript(";".join(DDL_STATEMENTS))
            _write_meta(connection, self._path)
            cursor = connection.execute(
                "INSERT INTO segment (name, endpoint_url, session_name, started_utc, state, config_json)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    segment_name,
                    self._endpoint_url,
                    self._session_name,
                    self._started_utc,
                    SegmentState.RECORDING.value,
                    json.dumps(dict(config or {}), default=str, sort_keys=True),
                ),
            )
            connection.commit()
            self._segment_id = int(cursor.lastrowid or 0)
        except sqlite3.Error as error:
            connection.rollback()
            raise RecordingError(f"Recording could not be started: {error}") from error
        finally:
            connection.close()

        self._state = SegmentState.RECORDING
        self._thread = threading.Thread(
            target=self._writer_loop, name="opcua-recording-writer", daemon=True
        )
        self._thread.start()
        return self._segment_info()

    def submit(self, row: RecordingRow) -> bool:
        """Queue one row. Never blocks, never raises, never claims a drop was lossless.

        Returns ``True`` when the row was accepted. A rejected row — a full
        queue or a stopped store — is counted and persisted as gap evidence.
        Every free-text field is passed through the shared secret redactor here,
        the one point a row must cross on its way to disk, so a registered
        password is never persisted in a recording either.
        """
        redact_row(row)
        if not self.is_active() or self._segment_id is None:
            self._record_drop(row, GapKind.OVERFLOW, "recording is not running")
            if self._segment_id is not None:
                # No writer thread remains to persist the evidence; commit it here.
                self._flush_pending_gaps()
            return False
        try:
            self._queue.put_nowait(row)
            return True
        except queue.Full:
            self._record_drop(row, GapKind.BACKPRESSURE, "writer queue full")
            return False

    def request_stop(self, reason: str = CloseReason.OPERATOR.value) -> None:
        """Ask the writer to finish and exit. Non-blocking; safe from any thread."""
        self._close_reason = reason or CloseReason.OPERATOR.value
        self._stop_requested.set()
        if self._state is SegmentState.RECORDING:
            self._state = SegmentState.CLOSING
        # The writer will notice the stop flag when it next drains; the
        # sentinel is an optimisation, not the mechanism.
        with contextlib.suppress(queue.Full):
            self._queue.put_nowait(_STOP)

    def close(self, timeout: float = 5.0, *, reason: str = CloseReason.OPERATOR.value) -> SegmentInfo:
        """Flush, checkpoint and close. Blocking by design — call off the UI thread.

        A writer that does not drain within ``timeout`` produces an explicit
        ``partial`` segment with a ``shutdown`` gap, never a hang and never a
        claim that the missing tail was recorded.
        """
        if self._segment_id is None:
            self._state = SegmentState.CLOSED
            return self._segment_info()
        self.request_stop(reason)
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        drained = thread is None or not thread.is_alive()
        if not drained:
            self._record_drop(
                None,
                GapKind.SHUTDOWN,
                "writer thread did not finish before the close timeout",
                count=False,
            )
        # Rows that raced the writer's exit are stranded in the queue; count them
        # so committed + dropped == offered holds after every close.
        if drained:
            try:
                while True:
                    item = self._queue.get_nowait()
                    if item is not _STOP:
                        self._record_drop(item, GapKind.SHUTDOWN, "row queued after the writer exited")
            except queue.Empty:
                pass
        # A stuck thread may still hold the connection; commit what we can from
        # here rather than losing the pending gaps silently.
        self._flush_pending_gaps()
        self._finish_segment(drained=drained)
        self._thread = None
        return self._segment_info()

    def status(self) -> RecordingStatus:
        """A point-in-time snapshot, read on a fresh read-only connection."""
        with self._counter_lock:
            dropped_by_table = dict(self._dropped_by_table)
            dropped_total = sum(dropped_by_table.values())
            samples = self._samples_written
            events = self._events_written
        problems: list[str] = []
        gap_count = 0
        if self._segment_id is not None and os.path.exists(self._path):
            try:
                connection = sqlite3.connect(f"file:{self._path}?mode=ro", uri=True, timeout=5.0)
            except sqlite3.Error as error:  # pragma: no cover - unreadable file
                problems.append(f"status read failed: {error}")
            else:
                try:
                    row = connection.execute(
                        "SELECT COUNT(*) FROM gap_record WHERE segment_id = ?", (self._segment_id,)
                    ).fetchone()
                    gap_count = int(row[0]) if row is not None else 0
                except sqlite3.Error as error:  # pragma: no cover - corrupt file
                    problems.append(f"status read failed: {error}")
                finally:
                    connection.close()
        size_bytes = os.path.getsize(self._path) if os.path.exists(self._path) else 0
        if self._writer_error:
            problems.append(self._writer_error)
        return RecordingStatus(
            path=self._path,
            state=self._state.value,
            active=self.is_active(),
            segment_id=self._segment_id,
            samples_written=samples,
            events_written=events,
            dropped_total=dropped_total,
            gap_count=gap_count,
            queued=self._queue.qsize(),
            size_bytes=size_bytes,
            close_reason=self._close_reason,
            problems=problems,
        )

    # -- writer thread -----------------------------------------------------
    def _writer_loop(self) -> None:
        connection: sqlite3.Connection | None = None
        batch: list[RecordingRow] = []
        # ``deadline`` exists only while a batch is open: an idle queue blocks
        # on the full flush interval instead of spinning on an expired deadline.
        deadline: float | None = None
        try:
            connection = self._connect(self._path)
            _apply_pragmas(connection, WRITER_PRAGMAS)
        except sqlite3.Error as error:
            self._fail(GapKind.WRITER_ERROR, f"writer could not open the database: {error}")
            return

        try:
            while True:
                timeout = self._flush_interval_s if deadline is None else max(0.0, deadline - time.monotonic())
                try:
                    item = self._queue.get(timeout=timeout)
                except queue.Empty:
                    item = None
                if item is _STOP:
                    self._drain(connection, batch)
                    break
                if item is not None:
                    batch.append(item)
                    if deadline is None:
                        deadline = time.monotonic() + self._flush_interval_s
                    if len(batch) >= self._batch_size:
                        self._commit(connection, batch)
                        batch = []
                        deadline = None
                        continue
                if deadline is not None and time.monotonic() >= deadline:
                    self._commit(connection, batch)
                    batch = []
                    deadline = None
                    continue
                if self._stop_requested.is_set():
                    self._drain(connection, batch)
                    break
        except sqlite3.Error as error:
            self._fail(_classify(error), f"writer failed: {error}", self._abandon(batch))
        except Exception as error:  # pragma: no cover - a writer must never die loudly
            self._fail(GapKind.WRITER_ERROR, f"writer failed: {error}", self._abandon(batch))
        finally:
            if connection is not None:
                with contextlib.suppress(sqlite3.Error):  # pragma: no cover - nothing useful left to do
                    connection.close()

    def _drain(self, connection: sqlite3.Connection, batch: list[RecordingRow]) -> None:
        """Take whatever is still queued, then commit it as the final batch."""
        try:
            while True:
                item = self._queue.get_nowait()
                if item is _STOP:
                    continue
                batch.append(item)
                if len(batch) >= self._batch_size:
                    self._commit(connection, batch)
                    batch = []
        except queue.Empty:
            pass
        if batch:
            self._commit(connection, batch)

    def _abandon(self, batch: list[RecordingRow]) -> list[RecordingRow]:
        """Take the rows a dying writer can no longer commit: the open batch
        plus whatever is still queued. Counting them keeps
        ``committed + dropped == offered`` true after a failure."""
        lost = list(batch)
        batch.clear()
        try:
            while True:
                item = self._queue.get_nowait()
                if item is not _STOP:
                    lost.append(item)
        except queue.Empty:
            pass
        return lost

    def _commit(self, connection: sqlite3.Connection, rows: list[RecordingRow]) -> None:
        """Commit ``rows`` and their batch witness inside one transaction.

        Rows are inserted with one ``executemany`` per table (not one
        ``execute`` per row): at the design rate the writer is statement-bound,
        and the batch witness — not the statement count — is what a reader
        verifies. ``first_id``/``last_id`` come from ``last_insert_rowid()``
        because one ``executemany`` into a rowid table fills contiguous ids.

        A monitored session's batches are all-samples, so that case takes a
        fast path with a single pass per row; a mixed batch (samples, events,
        connections, audits, gaps) takes the general one. Both write the same
        witness and the same rows.
        """
        pending = self._take_pending_gaps()
        if not rows and not pending:
            return
        if rows and not pending and all(type(row) is ValueSampleRow for row in rows):
            self._commit_samples(connection, rows)  # type: ignore[arg-type]
            return
        self._commit_mixed(connection, rows, pending)

    def _commit_samples(self, connection: sqlite3.Connection, rows: list[ValueSampleRow]) -> None:
        """The all-samples fast path: one pass per row, fixed statement set."""
        committed_utc = iso_utc(utc_now()) or ""
        segment_id = int(self._segment_id or 0)
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "INSERT INTO batch (segment_id, committed_utc, rows, counts_json) VALUES (?, ?, ?, ?)",
                (
                    segment_id,
                    committed_utc,
                    len(rows),
                    json.dumps({ValueSampleRow.table: len(rows)}, sort_keys=True),
                ),
            )
            batch_id = int(cursor.lastrowid or 0)
            self._assign_streams(connection, rows, committed_utc)
            params = []
            for row in rows:
                row.batch_id = batch_id
                row.segment_id = segment_id
                params.append(row.values())
            connection.executemany(_SAMPLE_INSERT, params)
            bounds = connection.execute("SELECT last_insert_rowid()").fetchone()
            first_id: int | None = None
            last_id: int | None = None
            if bounds is not None and bounds[0] is not None:
                last_id = int(bounds[0])
                first_id = last_id - len(rows) + 1
            connection.execute(
                "UPDATE batch SET first_id = ?, last_id = ? WHERE id = ?", (first_id, last_id, batch_id)
            )
            self._touch_streams(connection, rows)
            connection.commit()
        except sqlite3.Error:
            connection.rollback()
            raise
        with self._counter_lock:
            self._samples_written += len(rows)

    def _commit_mixed(
        self, connection: sqlite3.Connection, rows: list[RecordingRow], pending: list[GapRow]
    ) -> None:
        """Commit a batch that mixes row kinds (or carries gap evidence)."""
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.table] = counts.get(row.table, 0) + 1
        if pending:
            counts[GapRow.table] = counts.get(GapRow.table, 0) + len(pending)
        committed_utc = iso_utc(utc_now()) or ""
        segment_id = int(self._segment_id or 0)
        try:
            connection.execute("BEGIN IMMEDIATE")
            samples = [row for row in rows if isinstance(row, ValueSampleRow)]
            self._assign_streams(connection, samples, committed_utc)
            cursor = connection.execute(
                "INSERT INTO batch (segment_id, committed_utc, rows, counts_json) VALUES (?, ?, ?, ?)",
                (segment_id, committed_utc, len(rows) + len(pending), json.dumps(counts, sort_keys=True)),
            )
            batch_id = int(cursor.lastrowid or 0)
            groups: dict[str, list[RecordingRow]] = {}
            for row in [*rows, *pending]:
                row.batch_id = batch_id
                row.segment_id = segment_id
                groups.setdefault(row.table, []).append(row)
            first_id: int | None = None
            last_id: int | None = None
            for table, group in groups.items():
                columns = group[0].columns
                insert = (
                    f"INSERT INTO {table} ({', '.join(columns)})"
                    f" VALUES ({', '.join('?' for _ in columns)})"
                )
                connection.executemany(insert, [row.values() for row in group])
                bounds = connection.execute("SELECT last_insert_rowid()").fetchone()
                if bounds is not None and bounds[0] is not None:
                    high = int(bounds[0])
                    low = high - len(group) + 1
                    first_id = low if first_id is None else min(first_id, low)
                    last_id = high if last_id is None else max(last_id, high)
            connection.execute(
                "UPDATE batch SET first_id = ?, last_id = ? WHERE id = ?", (first_id, last_id, batch_id)
            )
            self._touch_streams(connection, samples)
            connection.commit()
        except sqlite3.Error:
            connection.rollback()
            raise
        with self._counter_lock:
            self._samples_written += len(samples)
            self._events_written += sum(1 for row in rows if isinstance(row, EventRow))

    def _assign_streams(
        self, connection: sqlite3.Connection, samples: list[ValueSampleRow], now: str
    ) -> None:
        """Create or reuse one stream row per sampled node, inside the batch.

        The writer thread owns stream bookkeeping so ``submit()`` stays free of
        any database access: a caller only ever touches the queue. The work is
        **per distinct node**, not per row: one multi-row ``INSERT OR IGNORE``
        and one ``IN`` lookup, so a 200-node batch costs two statements.
        """
        if not samples:
            return
        nodes = {row.node_id for row in samples}
        placeholders = ", ".join("(?, ?, ?, ?)" for _ in nodes)
        arguments: list[Any] = []
        for node_id in nodes:
            arguments.extend((self._segment_id, node_id, now, now))
        connection.execute(
            f"INSERT OR IGNORE INTO stream (segment_id, node_id, first_seen_utc, last_seen_utc)"
            f" VALUES {placeholders}",
            arguments,
        )
        found = connection.execute(
            f"SELECT node_id, id FROM stream WHERE segment_id = ? AND node_id IN ({', '.join('?' for _ in nodes)})",
            (self._segment_id, *nodes),
        ).fetchall()
        ids = {str(row[0]): int(row[1]) for row in found}
        for row in samples:
            row.stream_id = ids.get(row.node_id)

    def _touch_streams(self, connection: sqlite3.Connection, samples: list[ValueSampleRow]) -> None:
        """Refresh stream counters for every sampled node, inside the batch.

        One ``executemany`` for all touched streams — at the design rate a
        batch spans 200 nodes, and one statement per stream would make the
        writer statement-bound again.
        """
        counts: dict[int, int] = {}
        last_seen: dict[int, str] = {}
        for row in samples:
            stream_id = row.stream_id
            if stream_id is not None:
                counts[stream_id] = counts.get(stream_id, 0) + 1
                last_seen[stream_id] = max(last_seen.get(stream_id, ""), row.received_utc)
        if not counts:
            return
        connection.executemany(
            "UPDATE stream SET sample_count = sample_count + ?,"
            " first_seen_utc = COALESCE(first_seen_utc, ?), last_seen_utc = ? WHERE id = ?",
            [(count, last_seen[stream_id], last_seen[stream_id], stream_id) for stream_id, count in counts.items()],
        )

    # -- drops and gaps ----------------------------------------------------
    def _record_drop(
        self, row: RecordingRow | None, kind: GapKind, reason: str, *, count: bool = True
    ) -> None:
        """Queue gap evidence for a drop. Never raises.

        ``count=False`` marks a *diagnostic* gap (a writer failure, a close
        timeout): it persists the reason without inflating the dropped counters,
        so ``committed + dropped == offered`` stays exact for real row drops.
        """
        table = getattr(row, "table", "") if row is not None else "recording"
        with self._counter_lock:
            if count:
                self._dropped_by_table[table] = self._dropped_by_table.get(table, 0) + 1
            key = (kind.value, table)
            pending = self._pending_gaps.get(key)
            if pending is None:
                self._pending_gaps[key] = GapRow(
                    segment_id=self._segment_id or 0,
                    kind=kind.value,
                    dropped_count=1,
                    reason=f"{table}: {reason}",
                    detected_utc=iso_utc(utc_now()) or "",
                )
            else:
                pending.dropped_count += 1
                pending.detected_utc = iso_utc(utc_now()) or ""

    def _take_pending_gaps(self) -> list[GapRow]:
        with self._counter_lock:
            gaps = list(self._pending_gaps.values())
            self._pending_gaps.clear()
        return [gap for gap in gaps if gap.dropped_count > 0]

    def _flush_pending_gaps(self) -> bool:
        """Persist pending gap evidence on a fresh connection (close path).

        Returns ``True`` when the evidence reached the database. A writer parked
        inside its own transaction holds the write lock, so this connection uses
        the short close-path busy timeout; if the write still cannot proceed the
        gaps stay pending and the failure is named in ``status().problems`` — a
        drop is never silently forgotten.
        """
        gaps = self._take_pending_gaps()
        if not gaps or self._segment_id is None:
            return True
        try:
            connection = self._connect(self._path)
        except sqlite3.Error as error:
            self._note_unwritten_gaps(gaps, error)
            return False
        try:
            _apply_pragmas(connection, WRITER_PRAGMAS)
            _apply_pragmas(connection, CLOSE_PRAGMAS)
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "INSERT INTO batch (segment_id, committed_utc, rows, counts_json) VALUES (?, ?, ?, ?)",
                (
                    self._segment_id,
                    iso_utc(utc_now()) or "",
                    len(gaps),
                    json.dumps({"gap_record": len(gaps)}, sort_keys=True),
                ),
            )
            batch_id = int(cursor.lastrowid or 0)
            for gap in gaps:
                gap.batch_id = batch_id
                connection.execute(
                    f"INSERT INTO gap_record ({', '.join(gap.columns)})"
                    f" VALUES ({', '.join('?' for _ in gap.columns)})",
                    gap.values(),
                )
            connection.commit()
        except sqlite3.Error as error:
            connection.rollback()
            self._note_unwritten_gaps(gaps, error)
            return False
        finally:
            connection.close()
        return True

    def _note_unwritten_gaps(self, gaps: list[GapRow], error: BaseException) -> None:
        """Name a close-path gap write that could not proceed.

        A writer parked inside its own transaction holds the write lock, so a
        gap row physically cannot be written while it is stuck. The drop counts
        already live in ``_dropped_by_table``; naming the failure in
        ``_writer_error`` keeps the loss honest instead of silent.
        """
        if not gaps:
            return
        with self._counter_lock:
            self._writer_error = f"gap evidence could not be written while the writer held the lock: {error}"

    def _fail(self, kind: GapKind, message: str, lost: list[RecordingRow] | None = None) -> None:
        """Record a writer failure as an explicit partial state, never a silent one.

        ``lost`` carries the rows the dying writer can no longer commit; each is
        counted as dropped so the conservation invariant survives a failure.
        """
        self._writer_error = message
        self._close_reason = (
            CloseReason.DISK_FULL.value if kind is GapKind.DISK_FULL else CloseReason.WRITER_ERROR.value
        )
        self._state = SegmentState.PARTIAL
        for row in lost or ():
            self._record_drop(row, kind, f"writer failed: {message}")
        self._record_drop(None, kind, message, count=False)
        self._flush_pending_gaps()

    def _finish_segment(self, *, drained: bool) -> None:
        """Write the segment's final state on a fresh connection."""
        if self._segment_id is None:
            return
        if self._state is not SegmentState.PARTIAL:
            self._state = SegmentState.CLOSED if drained else SegmentState.PARTIAL
            if not drained:
                self._close_reason = CloseReason.SHUTDOWN.value
        self._stopped_utc = iso_utc(utc_now()) or ""
        with self._counter_lock:
            dropped = sum(self._dropped_by_table.values())
        try:
            connection = self._connect(self._path)
        except sqlite3.Error as error:
            with self._counter_lock:
                self._writer_error = f"segment state could not be written: {error}"
            return
        try:
            _apply_pragmas(connection, WRITER_PRAGMAS)
            _apply_pragmas(connection, CLOSE_PRAGMAS)
            connection.execute(
                "UPDATE segment SET state = ?, close_reason = ?, stopped_utc = ?,"
                " samples_written = ?, events_written = ?, dropped_total = ? WHERE id = ?",
                (
                    self._state.value,
                    self._close_reason,
                    iso_utc(utc_now()) or "",
                    self._samples_written,
                    self._events_written,
                    dropped,
                    self._segment_id,
                ),
            )
            connection.commit()
            if drained:
                # A failed checkpoint is not fatal: the rows are already committed.
                with contextlib.suppress(sqlite3.Error):  # pragma: no cover
                    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as error:
            connection.rollback()
            # The final state could not be persisted: say so instead of letting a
            # stale ``recording`` row read as if the segment were still live.
            with self._counter_lock:
                self._writer_error = f"segment state could not be written: {error}"
        finally:
            connection.close()

    def _segment_info(self) -> SegmentInfo:
        with self._counter_lock:
            dropped = sum(self._dropped_by_table.values())
            samples = self._samples_written
            events = self._events_written
        return SegmentInfo(
            id=self._segment_id or 0,
            name=Path(self._path).stem,
            endpoint_url=self._endpoint_url,
            session_name=self._session_name,
            started_utc=self._started_utc,
            state=self._state.value,
            stopped_utc=self._stopped_utc or None,
            close_reason=self._close_reason,
            samples_written=samples,
            events_written=events,
            dropped_total=dropped,
        )


def _classify(error: sqlite3.Error) -> GapKind:
    """Distinguish a full disk from a generic writer failure by its message."""
    return GapKind.DISK_FULL if "full" in str(error).lower() else GapKind.WRITER_ERROR


def _apply_pragmas(connection: sqlite3.Connection, pragmas: tuple[tuple[str, str], ...]) -> None:
    for name, value in pragmas:
        connection.execute(f"PRAGMA {name} = {value}")


def _write_meta(connection: sqlite3.Connection, path: str) -> None:
    """Write the document identity once. A foreign or newer file is refused."""
    existing = {
        str(row[0]): str(row[1])
        for row in connection.execute("SELECT key, value FROM meta").fetchall()
    }
    if existing and existing.get(META_FORMAT_KEY) != RECORDING_FORMAT:
        raise RecordingError(f"{path} is not an OPC UA Workbench recording (format {existing.get(META_FORMAT_KEY)!r}).")
    stored = existing.get(META_VERSION_KEY)
    if stored is not None and stored.isdigit() and int(stored) > SCHEMA_VERSION:
        raise RecordingError(
            f"This recording was written by a newer build (schema {stored}); this build reads up to"
            f" {SCHEMA_VERSION}."
        )
    from .. import __version__

    rows = {
        META_FORMAT_KEY: RECORDING_FORMAT,
        META_VERSION_KEY: str(SCHEMA_VERSION),
        "created_utc": iso_utc(utc_now()) or "",
        "application_version": __version__,
    }
    connection.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", list(rows.items()))


__all__ = ["ConnectionFactory", "RecordingStore"]
