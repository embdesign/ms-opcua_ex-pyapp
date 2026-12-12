"""Offline reading of a recording file: one read-only catalog, no client, no device.

``open_recording()`` opens a recording with SQLite's ``mode=ro`` URI and the
reader PRAGMAs (``query_only`` included), checks the document identity in the
``meta`` table, and hands back a :class:`RecordingCatalog` — the only way the
rest of the application reads a recording file. A foreign file, a file that is
not a database, a version this build does not know, or a missing file is
refused with a :class:`~opcua_workbench.errors.RecordingFormatError` naming the
reason; nothing is ever half-read.

The catalog is a bounded, paged reader:

* every row read is filtered by segment and, for samples, optionally by node
  id and a ``since``/``until`` window on the receive time;
* ``limit`` is always clamped to :data:`~opcua_workbench.defaults.MAX_RECORDING_QUERY_ROWS`,
  and paging runs on ``LIMIT``/``OFFSET`` over the rowid, so a reader never
  materialises a whole table;
* :meth:`RecordingCatalog.trend` reuses :mod:`opcua_workbench.trend` — the one
  series builder — over the stored values; there is no second trend path.

Nothing here imports ``asyncua``, ``asyncio`` or Qt, and nothing here can
contact a server: a recording is analysed offline or not at all
(``tests/unit/test_layer_boundaries.py`` enforces the import rules).
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from ..defaults import DEFAULT_RECORDING_QUERY_ROWS, MAX_RECORDING_QUERY_ROWS
from ..errors import RecordingError, RecordingFormatError
from ..models.common import iso_utc
from ..models.recording import RECORDING_FORMAT
from ..trend import TrendSeries, build_trend_series
from .records import (
    AuditRow,
    BatchInfo,
    ConnectionRow,
    EventRow,
    GapRow,
    SegmentInfo,
    StreamInfo,
    ValueSampleRow,
)
from .schema import (
    META_FORMAT_KEY,
    META_VERSION_KEY,
    READER_PRAGMAS,
    SCHEMA_FIRST_VERSION,
    SCHEMA_VERSION,
)

#: The columns of each table a catalog reads back, in row-record order.
_SEGMENT_COLUMNS = (
    "id",
    "name",
    "endpoint_url",
    "session_name",
    "started_utc",
    "stopped_utc",
    "state",
    "close_reason",
    "samples_written",
    "events_written",
    "dropped_total",
)


def _read_only_connection(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """A ``mode=ro`` connection with the reader PRAGMAs applied."""
    uri = f"{Path(path).resolve().as_uri()}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=5.0)
    except sqlite3.Error as error:
        raise RecordingFormatError(f"{path} could not be opened for reading: {error}") from error
    connection.row_factory = sqlite3.Row
    for name, value in READER_PRAGMAS:
        connection.execute(f"PRAGMA {name} = {value}")
    return connection


def _check_identity(meta: dict[str, str], path: str | os.PathLike[str]) -> None:
    """Refuse a foreign, unknown or newer recording before any row is read."""
    if not meta:
        raise RecordingFormatError(f"{path} is not an OPC UA Workbench recording (no document header).")
    if meta.get(META_FORMAT_KEY) != RECORDING_FORMAT:
        raise RecordingFormatError(
            f"{path} is not an OPC UA Workbench recording (format {meta.get(META_FORMAT_KEY)!r})."
        )
    stored = meta.get(META_VERSION_KEY, "")
    if not stored.isdigit():
        raise RecordingFormatError(f"{path} does not state a schema version this build understands.")
    version = int(stored)
    if version > SCHEMA_VERSION:
        raise RecordingFormatError(
            f"This recording was written by a newer build (schema {version}); this build reads up to"
            f" {SCHEMA_VERSION}."
        )
    if version < SCHEMA_FIRST_VERSION:
        raise RecordingFormatError(
            f"This recording uses schema {version}; this build reads schema {SCHEMA_FIRST_VERSION} and newer."
        )


def _bounded_limit(limit: int) -> int:
    """Clamp a requested page size to the reader bound; a negative limit reads nothing."""
    return max(0, min(int(limit), MAX_RECORDING_QUERY_ROWS))


def _as_time(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return iso_utc(value)
    return str(value)


def _parse_value(row: ValueSampleRow) -> Any:
    """The stored value, JSON-decoded when the writer stored a JSON form."""
    if row.value_json is not None:
        try:
            return json.loads(row.value_json)
        except (TypeError, ValueError):
            return row.value_text
    return row.value_text


class RecordingCatalog:
    """One read-only connection to one recording file, as a typed reader."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self._path = str(Path(path))
        if not os.path.exists(self._path):
            raise RecordingFormatError(f"{self._path} does not exist.")
        self._connection = _read_only_connection(self._path)
        self._closed = False
        try:
            meta = self.meta()
            _check_identity(meta, self._path)
        except Exception:
            self._connection.close()
            raise

    # -- context manager ----------------------------------------------------
    def __enter__(self) -> RecordingCatalog:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._closed = True
        with contextlib.suppress(sqlite3.Error):  # pragma: no cover - already closed
            self._connection.close()

    @property
    def path(self) -> str:
        return self._path

    def _require_open(self) -> None:
        """A closed catalog says so; it never pretends the file was unreadable."""
        if self._closed:
            raise RecordingError(f"{self._path} is closed; reopen it to read again.")

    # -- document identity ---------------------------------------------------
    def meta(self) -> dict[str, str]:
        self._require_open()
        try:
            rows = self._connection.execute("SELECT key, value FROM meta").fetchall()
        except sqlite3.Error as error:
            raise RecordingFormatError(f"{self._path} is not an OPC UA Workbench recording: {error}") from error
        return {str(row["key"]): str(row["value"]) for row in rows}

    # -- structure -------------------------------------------------------------
    def segments(self) -> list[SegmentInfo]:
        self._require_open()
        rows = self._connection.execute(
            f"SELECT {', '.join(_SEGMENT_COLUMNS)} FROM segment ORDER BY id"
        ).fetchall()
        return [self._to_segment(row) for row in rows]

    def segment(self, segment_id: int) -> SegmentInfo | None:
        self._require_open()
        row = self._connection.execute(
            f"SELECT {', '.join(_SEGMENT_COLUMNS)} FROM segment WHERE id = ?", (segment_id,)
        ).fetchone()
        return self._to_segment(row) if row is not None else None

    def streams(self, segment_id: int) -> list[StreamInfo]:
        self._require_open()
        rows = self._connection.execute(
            "SELECT id, segment_id, node_id, first_seen_utc, last_seen_utc, sample_count, dropped_count"
            " FROM stream WHERE segment_id = ? ORDER BY id",
            (segment_id,),
        ).fetchall()
        return [
            StreamInfo(
                id=int(row["id"]),
                segment_id=int(row["segment_id"]),
                node_id=str(row["node_id"]),
                first_seen_utc=row["first_seen_utc"],
                last_seen_utc=row["last_seen_utc"],
                sample_count=int(row["sample_count"]),
                dropped_count=int(row["dropped_count"]),
            )
            for row in rows
        ]

    def batches(self, segment_id: int) -> list[BatchInfo]:
        self._require_open()
        rows = self._connection.execute(
            "SELECT id, segment_id, committed_utc, rows, counts_json, first_id, last_id"
            " FROM batch WHERE segment_id = ? ORDER BY id",
            (segment_id,),
        ).fetchall()
        return [
            BatchInfo(
                id=int(row["id"]),
                segment_id=int(row["segment_id"]),
                committed_utc=str(row["committed_utc"]),
                rows=int(row["rows"]),
                counts_json=str(row["counts_json"]),
                first_id=row["first_id"],
                last_id=row["last_id"],
            )
            for row in rows
        ]

    # -- rows ------------------------------------------------------------------
    def samples(
        self,
        segment_id: int,
        *,
        node_ids: Sequence[str] = (),
        since: datetime | str | None = None,
        until: datetime | str | None = None,
        limit: int = DEFAULT_RECORDING_QUERY_ROWS,
        offset: int = 0,
    ) -> list[ValueSampleRow]:
        where, params = self._window(segment_id, node_ids, since, until)
        rows = self._select("value_sample", where, params, offset=offset, limit=limit)
        return [
            ValueSampleRow(
                segment_id=int(row["segment_id"]),
                sequence=int(row["sequence"]),
                node_id=str(row["node_id"]),
                status=str(row["status"]),
                value_text=str(row["value_text"]),
                received_utc=str(row["received_utc"]),
                stream_id=row["stream_id"],
                variant_type=row["variant_type"],
                value_json=row["value_json"],
                source_timestamp=row["source_timestamp"],
                server_timestamp=row["server_timestamp"],
                truncated=bool(row["truncated"]),
                batch_id=row["batch_id"],
            )
            for row in rows
        ]

    def count_samples(
        self,
        segment_id: int,
        *,
        node_ids: Sequence[str] = (),
        since: datetime | str | None = None,
        until: datetime | str | None = None,
    ) -> int:
        where, params = self._window(segment_id, node_ids, since, until)
        return self._count("value_sample", where, params)

    def events(
        self,
        segment_id: int,
        *,
        limit: int = DEFAULT_RECORDING_QUERY_ROWS,
        offset: int = 0,
        since: datetime | str | None = None,
        until: datetime | str | None = None,
    ) -> list[EventRow]:
        where = ["segment_id = ?"]
        params: list[Any] = [segment_id]
        for clause, value in (("received_utc >= ?", _as_time(since)), ("received_utc <= ?", _as_time(until))):
            if value is not None:
                where.append(clause)
                params.append(value)
        rows = self._select("event_record", where, params, offset=offset, limit=limit)
        return [
            EventRow(
                segment_id=int(row["segment_id"]),
                sequence=int(row["sequence"]),
                received_utc=str(row["received_utc"]),
                event_type=str(row["event_type"]),
                event_type_id=str(row["event_type_id"]),
                source_node=str(row["source_node"]),
                source_name=str(row["source_name"]),
                severity=row["severity"],
                message=str(row["message"]),
                time_utc=row["time_utc"],
                receive_time_utc=row["receive_time_utc"],
                event_id=str(row["event_id"]),
                condition_node_id=str(row["condition_node_id"]),
                fields_json=str(row["fields_json"]),
                batch_id=row["batch_id"],
            )
            for row in rows
        ]

    def count_events(self, segment_id: int) -> int:
        return self._count("event_record", ["segment_id = ?"], [segment_id])

    def connections(self, segment_id: int, *, limit: int = DEFAULT_RECORDING_QUERY_ROWS) -> list[ConnectionRow]:
        rows = self._select(
            "connection_record",
            ["segment_id = ?"],
            [segment_id],
            offset=0,
            limit=limit,
        )
        return [
            ConnectionRow(
                segment_id=int(row["segment_id"]),
                state=str(row["state"]),
                observed_utc=str(row["observed_utc"]),
                previous_state=row["previous_state"],
                detail=str(row["detail"]),
                source=str(row["source"]),
                batch_id=row["batch_id"],
            )
            for row in rows
        ]

    def audits(self, segment_id: int, *, limit: int = DEFAULT_RECORDING_QUERY_ROWS) -> list[AuditRow]:
        rows = self._select("audit_record", ["segment_id = ?"], [segment_id], offset=0, limit=limit)
        return [
            AuditRow(
                segment_id=int(row["segment_id"]),
                kind=str(row["kind"]),
                operation=str(row["operation"]),
                outcome=str(row["outcome"]),
                requested_utc=str(row["requested_utc"]),
                target=str(row["target"]),
                detail=str(row["detail"]),
                authority=str(row["authority"]),
                batch_id=row["batch_id"],
            )
            for row in rows
        ]

    def gaps(self, segment_id: int, *, limit: int = DEFAULT_RECORDING_QUERY_ROWS) -> list[GapRow]:
        rows = self._select("gap_record", ["segment_id = ?"], [segment_id], offset=0, limit=limit)
        return [
            GapRow(
                segment_id=int(row["segment_id"]),
                kind=str(row["kind"]),
                dropped_count=int(row["dropped_count"]),
                reason=str(row["reason"]),
                detected_utc=str(row["detected_utc"]),
                stream_id=row["stream_id"],
                first_sequence=row["first_sequence"],
                last_sequence=row["last_sequence"],
                batch_id=row["batch_id"],
            )
            for row in rows
        ]

    def count_gaps(self, segment_id: int) -> int:
        return self._count("gap_record", ["segment_id = ?"], [segment_id])

    # -- trends (the one path, reused) ------------------------------------------
    def trend(
        self,
        segment_id: int,
        node_id: str,
        *,
        since: datetime | str | None = None,
        until: datetime | str | None = None,
        limit: int = DEFAULT_RECORDING_QUERY_ROWS,
    ) -> TrendSeries:
        """The numeric series of one node, built by ``trend.py`` from stored values.

        The series is a view of what the recording already holds: values that are
        not a single number are counted in ``skipped``, never coerced, and the x
        axis is time only when every point carries a timestamp.
        """
        from ..models.graph import ValueSnapshot

        rows = self.samples(segment_id, node_ids=(node_id,), since=since, until=until, limit=limit)
        snapshots = [
            ValueSnapshot(
                value=_parse_value(row),
                status=row.status,
                variant_type=row.variant_type,
                source_timestamp=row.source_timestamp,
                server_timestamp=row.server_timestamp,
            )
            for row in rows
        ]
        return build_trend_series(snapshots)

    # -- internals ---------------------------------------------------------------
    def _window(
        self,
        segment_id: int,
        node_ids: Iterable[str],
        since: datetime | str | None,
        until: datetime | str | None,
    ) -> tuple[list[str], list[Any]]:
        where = ["segment_id = ?"]
        params: list[Any] = [segment_id]
        wanted = [str(node_id) for node_id in node_ids]
        if wanted:
            where.append(f"node_id IN ({', '.join('?' for _ in wanted)})")
            params.extend(wanted)
        for clause, value in (("received_utc >= ?", _as_time(since)), ("received_utc <= ?", _as_time(until))):
            if value is not None:
                where.append(clause)
                params.append(value)
        return where, params

    def _select(
        self,
        table: str,
        where: Sequence[str],
        params: Sequence[Any],
        *,
        offset: int,
        limit: int,
    ) -> list[sqlite3.Row]:
        bounded = max(0, min(int(limit), MAX_RECORDING_QUERY_ROWS))
        self._require_open()
        sql = f"SELECT * FROM {table} WHERE {' AND '.join(where)} ORDER BY id LIMIT ? OFFSET ?"  # noqa: S608
        return self._connection.execute(sql, [*params, bounded, max(0, int(offset))]).fetchall()

    def _count(self, table: str, where: Sequence[str], params: Sequence[Any]) -> int:
        self._require_open()
        sql = f"SELECT COUNT(*) FROM {table} WHERE {' AND '.join(where)}"  # noqa: S608
        row = self._connection.execute(sql, list(params)).fetchone()
        return int(row[0]) if row is not None else 0

    def _to_segment(self, row: sqlite3.Row) -> SegmentInfo:
        return SegmentInfo(
            id=int(row["id"]),
            name=str(row["name"]),
            endpoint_url=str(row["endpoint_url"]),
            session_name=str(row["session_name"]),
            started_utc=str(row["started_utc"]),
            state=str(row["state"]),
            stopped_utc=row["stopped_utc"],
            close_reason=str(row["close_reason"]),
            samples_written=int(row["samples_written"]),
            events_written=int(row["events_written"]),
            dropped_total=int(row["dropped_total"]),
        )


def open_recording(path: str | os.PathLike[str]) -> RecordingCatalog:
    """Open a recording file read-only; refuse anything this build must not read."""
    return RecordingCatalog(path)


__all__ = ["RecordingCatalog", "open_recording"]
