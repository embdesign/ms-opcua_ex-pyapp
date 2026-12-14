"""The recording writer: one thread, transactional batches, drop-newest backpressure.

Producers (the asyncio thread) only ever call :meth:`RecordingStore.offer`, which
never blocks. When the bounded queue is full the **newest** row is dropped, the
drop is counted, and the writer persists a ``gaps`` row, so a recording can never
look complete when it is not. ``committed + dropped == offered`` holds at all
times, and each batch writes its own ``batches`` row as the durability witness.
"""

from __future__ import annotations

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


@dataclass(frozen=True, slots=True)
class StoreStats:
    """What the writer has seen and written so far."""

    offered: int = 0
    committed: int = 0
    dropped: int = 0
    batches: int = 0
    gaps: int = 0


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

    # -- facts ------------------------------------------------------------
    @property
    def path(self) -> Path:
        return self._path

    @property
    def running(self) -> bool:
        return self._thread is not None

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._connection = connect(self._path)
        self._thread = threading.Thread(target=self._run, name="recording-writer", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Drain the queue, write what is left, and close the database."""
        thread = self._thread
        if thread is None:
            return
        self._queue.put(_STOP)
        thread.join()
        self._thread = None
        if self._connection is not None:
            self._connection.close()
            self._connection = None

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
        try:
            self._queue.put_nowait(("gap", gap))
        except queue.Full:
            with self._lock:
                self._dropped_since_gap += 1

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until the queue is empty and the last batch is written."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                idle = self._queue.empty() and self._in_flight == 0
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
            )

    # -- the writer -------------------------------------------------------
    def _run(self) -> None:
        assert self._connection is not None
        while True:
            batch: list[Any] = []
            stop = False
            try:
                first = self._queue.get(timeout=self._flush_interval_s)
            except queue.Empty:
                self._write_gap_if_needed()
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
                try:
                    self._write_batch(batch)
                finally:
                    with self._lock:
                        self._in_flight -= 1
            self._write_gap_if_needed()
            if stop:
                return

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
            connection.execute("ROLLBACK")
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
