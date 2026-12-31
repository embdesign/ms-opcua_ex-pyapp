"""The recording writer: one thread, transactional batches, drop-newest backpressure.

Producers (the asyncio thread) only ever call :meth:`RecordingStore.offer`, which
never blocks. When the bounded queue is full the **newest** row is dropped, the
drop is counted, and the writer persists a ``gaps`` row, so a recording can never
look complete when it is not. ``committed + dropped == offered`` holds at all
times, and each batch writes its own ``batches`` row as the durability witness.

A write that fails (a full disk, an I/O error) is **reported, never hidden**:
the writer stops instead of dying silently, marks the store failed with the
reason, counts the rows it could not write as dropped (so the conservation
invariant still holds) and refuses further rows rather than queueing them
forever. What was committed before the failure stays committed; the failure
itself cannot be written into the file that is failing, so it is reported to the
caller through :class:`StoreStats` and the running process.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import defaults
from .records import COLUMNS, GapRow
from .schema import connect

_STOP = object()
_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class StoreStats:
    """What the writer has seen and written so far."""

    offered: int = 0
    committed: int = 0
    dropped: int = 0
    batches: int = 0
    gaps: int = 0
    failed: bool = False
    failure: str = ""


class RecordingStore:
    """One writing thread over one SQLite database."""

    def __init__(
        self,
        path: Path | str,
        *,
        batch_size: int = defaults.RECORDING_BATCH_ROWS,
        max_pending: int = defaults.RECORDING_MAX_PENDING_ROWS,
        flush_interval_s: float = defaults.RECORDING_FLUSH_INTERVAL_S,
    ) -> None:
        self._path = Path(path)
        self._batch_size = max(1, int(batch_size))
        self._flush_interval_s = max(0.0, float(flush_interval_s))
        self._queue: queue.Queue[Any] = queue.Queue(maxsize=max(1, int(max_pending)))
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._connection: Any = None
        self._offered = 0
        self._committed = 0
        self._dropped = 0
        self._batches = 0
        self._gaps = 0
        self._dropped_since_gap = 0
        self._in_flight = 0
        self._failure = ""
        self._closing = False

    # -- facts ------------------------------------------------------------
    @property
    def path(self) -> Path:
        return self._path

    @property
    def running(self) -> bool:
        """True while the writer can still accept rows."""
        with self._lock:
            usable = not self._failure and not self._closing
        return self._thread is not None and usable

    @property
    def failure(self) -> str:
        """The reason the writer stopped, or an empty string while it is healthy."""
        with self._lock:
            return self._failure

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._connection = connect(self._path)
        self._closing = False
        self._thread = threading.Thread(target=self._run, name="recording-writer", daemon=True)
        self._thread.start()

    def close(self, timeout: float = 10.0) -> None:
        """Drain the queue, write what is left, and close the database.

        Never blocks forever: a writer that already stopped (a failed write) is
        joined at once, and one that is wedged on a blocked disk write gets a
        bounded stop request and keeps its connection (closing a connection a
        thread is using would be worse than a late close). The thread is a
        daemon, so a wedged writer cannot keep the process alive.
        """
        thread = self._thread
        if thread is None:
            self._close_connection()
            return
        with self._lock:
            self._closing = True
        if thread.is_alive():
            try:
                self._queue.put(_STOP, timeout=min(max(timeout, 0.0), 1.0))
            except queue.Full:
                _logger.warning(
                    "The recording writer is still busy; closing %s without a final flush.",
                    self._path,
                )
        thread.join(timeout=timeout)
        if thread.is_alive():
            _logger.warning(
                "The recording writer did not stop within %.1f s; it keeps %s open.",
                timeout,
                self._path,
            )
            return
        self._thread = None
        self._close_connection()

    def __enter__(self) -> RecordingStore:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # -- producing --------------------------------------------------------
    def offer(self, row: Any) -> bool:
        """Queue one row; returns ``False`` when it was dropped (newest loses)."""
        with self._lock:
            self._offered += 1
            if self._failure or self._closing:
                # The writer stopped (or is stopping): queueing would claim a row
                # it can never write.
                self._dropped += 1
                return False
        try:
            self._queue.put_nowait(row)
            return True
        except queue.Full:
            with self._lock:
                self._dropped += 1
                self._dropped_since_gap += 1
            return False

    def offer_gap(self, gap: GapRow) -> None:
        """Ask for a gap row to be written (used when a region is known to be missing)."""
        if self.failure:
            return
        try:
            self._queue.put_nowait(("gap", gap))
        except queue.Full:
            with self._lock:
                self._dropped_since_gap += 1

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until the queue is empty and the last batch is written.

        ``False`` means the rows are **not** all in the file: either the budget
        expired or the writer stopped on a write failure.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                failed = bool(self._failure)
                idle = self._queue.empty() and self._in_flight == 0
            if failed:
                return False
            if idle:
                return True
            time.sleep(0.01)
        return False

    def stats(self) -> StoreStats:
        with self._lock:
            return StoreStats(
                offered=self._offered,
                committed=self._committed,
                dropped=self._dropped,
                batches=self._batches,
                gaps=self._gaps,
                failed=bool(self._failure),
                failure=self._failure,
            )

    # -- the writer -------------------------------------------------------
    def _run(self) -> None:
        while True:
            batch: list[Any] = []
            stop = False
            try:
                first = self._queue.get(timeout=self._flush_interval_s)
            except queue.Empty:
                if self._write_gap_safely():
                    break
                continue
            if first is _STOP:
                stop = True
            else:
                batch.append(first)
            while len(batch) < self._batch_size:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                if item is _STOP:
                    stop = True
                    break
                batch.append(item)
            if batch:
                with self._lock:
                    self._in_flight += 1
                failed = False
                try:
                    self._write_batch(batch)
                except Exception as exc:
                    failed = True
                    self._fail(exc, batch)
                finally:
                    with self._lock:
                        self._in_flight -= 1
                if failed:
                    break
            if self._write_gap_safely():
                break
            if stop:
                self._thread = None
                self._close_connection()
                return
        # The writer stopped on a failure: everything still queued can no longer
        # be written, so it is counted as dropped instead of waiting forever.
        self._drain_after_failure()
        self._thread = None
        self._close_connection()

    def _write_gap_safely(self) -> bool:
        """Write a pending gap row; ``True`` when that failed and the writer stopped."""
        try:
            self._write_gap_if_needed()
        except Exception as exc:
            self._fail(exc)
            return True
        return False

    def _fail(self, exc: BaseException, batch: list[Any] | None = None) -> None:
        """Record a write failure and count the rows that were not written."""
        lost = 0
        for row in batch or []:
            if isinstance(row, tuple) and row and row[0] == "gap":
                continue
            lost += 1
        _logger.error(
            "The recording writer stopped: %s: %s (%d row(s) of this batch were not written; %s)",
            type(exc).__name__,
            exc,
            lost,
            self._path,
        )
        with self._lock:
            if not self._failure:
                self._failure = f"{type(exc).__name__}: {exc}"
            self._dropped += lost

    def _drain_after_failure(self) -> None:
        lost = 0
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is _STOP:
                continue
            if isinstance(item, tuple) and item and item[0] == "gap":
                continue
            lost += 1
        if lost:
            with self._lock:
                self._dropped += lost

    def _close_connection(self) -> None:
        connection = self._connection
        self._connection = None
        if connection is None:
            return
        try:
            connection.close()
        except Exception:  # the connection that just failed may also fail to close
            _logger.debug("Closing the failed recording connection raised.", exc_info=True)

    def _write_batch(self, batch: list[Any]) -> None:
        connection = self._connection
        assert connection is not None
        rows = [row for row in batch if not (isinstance(row, tuple) and row and row[0] == "gap")]
        gaps = [row[1] for row in batch if isinstance(row, tuple) and row and row[0] == "gap"]
        opened_ns = time.time_ns()
        try:
            connection.execute("BEGIN IMMEDIATE")
            with self._lock:
                dropped_before = self._dropped
            cursor = connection.execute(
                "INSERT INTO batches(opened_ns, committed_ns, rows, dropped_before) VALUES (?,?,?,?)",
                (opened_ns, opened_ns, len(rows), dropped_before),
            )
            batch_id = int(cursor.lastrowid or 0)
            by_table: dict[str, list[tuple[Any, ...]]] = {}
            for row in rows:
                by_table.setdefault(row.table, []).append(row.to_tuple())
            for table, values in by_table.items():
                columns = ", ".join(COLUMNS[table])
                placeholders = ", ".join("?" for _ in COLUMNS[table])
                connection.executemany(
                    f"INSERT INTO {table}(batch_id, {columns}) VALUES (?, {placeholders})",
                    [(batch_id, *value) for value in values],
                )
            for gap in gaps:
                connection.execute(
                    "INSERT INTO gaps(at_ns, dropped, reason) VALUES (?,?,?)",
                    (gap.at_ns, gap.dropped, gap.reason),
                )
            connection.execute("COMMIT")
        except Exception:
            try:
                connection.execute("ROLLBACK")
            except Exception:  # a failing disk may refuse the rollback too
                _logger.debug("Rolling back the failed recording batch raised.", exc_info=True)
            raise
        with self._lock:
            self._committed += len(rows)
            self._batches += 1
            self._gaps += len(gaps)

    def _write_gap_if_needed(self) -> None:
        with self._lock:
            dropped = self._dropped_since_gap
            if dropped <= 0:
                return
            self._dropped_since_gap = 0
        self._write_batch([("gap", GapRow(at_ns=time.time_ns(), dropped=dropped))])


__all__ = ["RecordingStore", "StoreStats"]
