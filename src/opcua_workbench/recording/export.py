"""Streamed JSON and CSV export of one recording segment (pure, offline).

The recordings page offers *Export JSON…* and *Export CSV…*; both go through
this module, so the file a user hands to another tool is the same document the
headless tools would write. The writers page the catalog (``LIMIT``/``OFFSET``
over the rowid) and write incrementally to a temporary file that is renamed
into place, so a failed export never leaves a half-written target behind.

The JSON document is versioned — ``format`` + ``version`` — and carries a
**coverage** block that states what the file holds: the rows the segment
offers, the rows written, the rows the store dropped, the persisted gaps, and
whether the export was cut at :data:`~opcua_workbench.defaults.MAX_RECORDING_EXPORT_ROWS`.
A cut is named there, never silent.

The CSV is one header row plus one row per sample or event, UTF-8 with BOM
(like the history log), quoted by the ``csv`` module. The column constants
below are the header: a test asserts the file's first line equals them.

These writers export exactly the rows the recording already holds — they page
a :class:`~opcua_workbench.recording.query.RecordingCatalog` and never read a
server, never re-decode a value into a new shape, and never invent a timestamp.
"""

from __future__ import annotations

import contextlib
import csv
import json
import os
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..defaults import DEFAULT_RECORDING_QUERY_ROWS, MAX_RECORDING_EXPORT_ROWS
from ..errors import ExportError
from ..models.common import iso_utc, utc_now
from ..models.recording import RECORDING_FORMAT
from .query import RecordingCatalog
from .records import EventRow, ValueSampleRow

#: ``format`` of the export document (the same identity as the recording itself).
EXPORT_FORMAT = RECORDING_FORMAT
#: Document version; bump it when the exported row shape changes.
EXPORT_VERSION = 1

#: Header of the samples CSV, in column order.
SAMPLE_COLUMNS: tuple[str, ...] = (
    "sequence",
    "node_id",
    "status",
    "variant_type",
    "value_json",
    "value_text",
    "source_timestamp",
    "server_timestamp",
    "received_utc",
    "truncated",
    "batch_id",
)

#: Header of the events CSV, in column order.
EVENT_COLUMNS: tuple[str, ...] = (
    "sequence",
    "event_type",
    "event_type_id",
    "source_node",
    "source_name",
    "severity",
    "message",
    "time_utc",
    "receive_time_utc",
    "event_id",
    "condition_node_id",
    "fields_json",
    "received_utc",
    "batch_id",
)

#: Rows fetched from the catalog per page while streaming.
_PAGE_ROWS = min(DEFAULT_RECORDING_QUERY_ROWS, 2_000)


@dataclass(slots=True)
class ExportReport:
    """What an export wrote, including the honest coverage of the file."""

    path: str
    table: str
    rows_requested: int
    rows_written: int
    dropped: int
    gaps: int
    truncated: bool

    def summary_text(self) -> str:
        text = (
            f"Exported {self.rows_written} of {self.rows_requested} {self.table} row(s) to {self.path}"
            f"; {self.dropped} dropped, {self.gaps} gap record(s)."
        )
        if self.truncated:
            text += f" Cut at the {MAX_RECORDING_EXPORT_ROWS}-row export limit — not the whole segment."
        return text


def _coverage(
    catalog: RecordingCatalog, segment_id: int, *, requested: int, written: int, truncated: bool
) -> dict[str, Any]:
    segment = catalog.segment(segment_id)
    dropped = segment.dropped_total if segment is not None else 0
    return {
        "rows_requested": requested,
        "rows_written": written,
        "dropped": dropped,
        "gaps": catalog.count_gaps(segment_id),
        "truncated": truncated,
    }


def _recording_block(catalog: RecordingCatalog, segment_id: int) -> dict[str, Any]:
    segment = catalog.segment(segment_id)
    if segment is None:
        raise ExportError(f"Segment {segment_id} does not exist in {catalog.path}.")
    return {
        "path": catalog.path,
        "endpoint_url": segment.endpoint_url,
        "session_name": segment.session_name,
        "segment": {
            "id": segment.id,
            "name": segment.name,
            "started_utc": segment.started_utc,
            "stopped_utc": segment.stopped_utc,
            "state": segment.state,
            "close_reason": segment.close_reason,
        },
    }


@contextmanager
def _atomic_text(target: Path, *, encoding: str, newline: str) -> Iterator[Any]:
    """Yield a temp-file handle that is renamed onto ``target`` on success."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ExportError(f"Could not create {target.parent}: {exc}") from exc
    temporary = target.with_name(f".{target.name}.tmp")
    try:
        with open(temporary, "w", encoding=encoding, newline=newline) as handle:
            yield handle
        temporary.replace(target)
    except OSError as exc:
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise ExportError(f"Could not write {target}: {exc}") from exc


def _iter_samples(
    catalog: RecordingCatalog,
    segment_id: int,
    *,
    node_ids: Sequence[str],
    since: datetime | str | None,
    until: datetime | str | None,
    max_rows: int,
) -> Iterator[ValueSampleRow]:
    yield from _paged(
        lambda offset, limit: catalog.samples(
            segment_id, node_ids=node_ids, since=since, until=until, limit=limit, offset=offset
        ),
        max_rows,
    )


def _iter_events(
    catalog: RecordingCatalog,
    segment_id: int,
    *,
    max_rows: int,
) -> Iterator[EventRow]:
    yield from _paged(lambda offset, limit: catalog.events(segment_id, limit=limit, offset=offset), max_rows)


def _paged(fetch: Any, max_rows: int) -> Iterator[Any]:
    offset = 0
    written = 0
    while written < max_rows:
        limit = min(_PAGE_ROWS, max_rows - written)
        page = fetch(offset, limit)
        if not page:
            return
        yield from page
        written += len(page)
        offset += len(page)
        if len(page) < limit:
            return


def _sample_document(row: ValueSampleRow) -> dict[str, Any]:
    return {
        "sequence": row.sequence,
        "node_id": row.node_id,
        "status": row.status,
        "variant_type": row.variant_type,
        "value_json": row.value_json,
        "value_text": row.value_text,
        "source_timestamp": row.source_timestamp,
        "server_timestamp": row.server_timestamp,
        "received_utc": row.received_utc,
        "truncated": row.truncated,
        "batch_id": row.batch_id,
    }


def _event_document(row: EventRow) -> dict[str, Any]:
    return {
        "sequence": row.sequence,
        "event_type": row.event_type,
        "event_type_id": row.event_type_id,
        "source_node": row.source_node,
        "source_name": row.source_name,
        "severity": row.severity,
        "message": row.message,
        "time_utc": row.time_utc,
        "receive_time_utc": row.receive_time_utc,
        "event_id": row.event_id,
        "condition_node_id": row.condition_node_id,
        "fields_json": row.fields_json,
        "received_utc": row.received_utc,
        "batch_id": row.batch_id,
    }


def export_recording_json(
    catalog: RecordingCatalog,
    segment_id: int,
    path: str | os.PathLike[str],
    *,
    node_ids: Sequence[str] = (),
    since: datetime | str | None = None,
    until: datetime | str | None = None,
    include_events: bool = True,
    max_rows: int = MAX_RECORDING_EXPORT_ROWS,
    exported_at: datetime | None = None,
) -> ExportReport:
    """Stream one segment as the versioned JSON document; return its coverage.

    The rows are written page by page; the coverage block is written last, from
    what was actually written — the document never claims more than it holds.
    """
    target = Path(path)
    cap = max(0, min(int(max_rows), MAX_RECORDING_EXPORT_ROWS))
    requested = catalog.count_samples(segment_id, node_ids=node_ids, since=since, until=until)
    written = 0
    with _atomic_text(target, encoding="utf-8", newline="\n") as handle:
        header = {
            "format": EXPORT_FORMAT,
            "version": EXPORT_VERSION,
            "exported_utc": iso_utc(exported_at or utc_now()),
            "recording": _recording_block(catalog, segment_id),
        }
        handle.write("{\n")
        for key, value in header.items():
            handle.write(f"{json.dumps(key)}: {json.dumps(value, ensure_ascii=False, default=str)},\n")
        handle.write('"samples": [')
        first = True
        for row in _iter_samples(
            catalog, segment_id, node_ids=node_ids, since=since, until=until, max_rows=cap
        ):
            handle.write("" if first else ",")
            handle.write("\n    ")
            handle.write(json.dumps(_sample_document(row), ensure_ascii=False, default=str))
            first = False
            written += 1
        handle.write("\n  ],\n" if not first else "],\n")
        if include_events:
            handle.write('"events": [')
            first = True
            for event_row in _iter_events(catalog, segment_id, max_rows=cap):
                handle.write("" if first else ",")
                handle.write("\n    ")
                handle.write(json.dumps(_event_document(event_row), ensure_ascii=False, default=str))
                first = False
            handle.write("\n  ],\n" if not first else "],\n")
        coverage = _coverage(
            catalog, segment_id, requested=requested, written=written, truncated=written < requested
        )
        handle.write(f'"coverage": {json.dumps(coverage, ensure_ascii=False)}\n')
        handle.write("}\n")
    return ExportReport(
        path=str(target),
        table="value_sample",
        rows_requested=requested,
        rows_written=written,
        dropped=coverage["dropped"],
        gaps=coverage["gaps"],
        truncated=coverage["truncated"],
    )


def _sample_csv_row(row: ValueSampleRow) -> list[Any]:
    return [
        row.sequence,
        row.node_id,
        row.status,
        row.variant_type or "",
        row.value_json if row.value_json is not None else "",
        row.value_text,
        row.source_timestamp or "",
        row.server_timestamp or "",
        row.received_utc,
        "true" if row.truncated else "false",
        row.batch_id if row.batch_id is not None else "",
    ]


def _event_csv_row(row: EventRow) -> list[Any]:
    return [
        row.sequence,
        row.event_type,
        row.event_type_id,
        row.source_node,
        row.source_name,
        row.severity if row.severity is not None else "",
        row.message,
        row.time_utc or "",
        row.receive_time_utc or "",
        row.event_id,
        row.condition_node_id,
        row.fields_json,
        row.received_utc,
        row.batch_id if row.batch_id is not None else "",
    ]


def _csv_source(
    catalog: RecordingCatalog,
    segment_id: int,
    table: str,
    *,
    node_ids: Sequence[str],
    since: datetime | str | None,
    until: datetime | str | None,
    cap: int,
) -> tuple[tuple[str, ...], int, Iterator[Any], Callable[[Any], list[Any]]]:
    """The header, row count, row stream and row mapper for one exportable table."""
    if table == "value_sample":
        return (
            SAMPLE_COLUMNS,
            catalog.count_samples(segment_id, node_ids=node_ids, since=since, until=until),
            _iter_samples(catalog, segment_id, node_ids=node_ids, since=since, until=until, max_rows=cap),
            _sample_csv_row,
        )
    if table == "event_record":
        return (
            EVENT_COLUMNS,
            catalog.count_events(segment_id),
            _iter_events(catalog, segment_id, max_rows=cap),
            _event_csv_row,
        )
    raise ExportError(f"Unsupported recording export table {table!r}.")


def export_recording_csv(
    catalog: RecordingCatalog,
    segment_id: int,
    path: str | os.PathLike[str],
    *,
    table: str = "value_sample",
    node_ids: Sequence[str] = (),
    since: datetime | str | None = None,
    until: datetime | str | None = None,
    max_rows: int = MAX_RECORDING_EXPORT_ROWS,
) -> ExportReport:
    """Stream one table of a segment as CSV (UTF-8 with BOM); return its coverage."""
    target = Path(path)
    cap = max(0, min(int(max_rows), MAX_RECORDING_EXPORT_ROWS))
    columns, requested, rows, to_row = _csv_source(
        catalog, segment_id, table, node_ids=node_ids, since=since, until=until, cap=cap
    )
    written = 0
    with _atomic_text(target, encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        for record in rows:
            writer.writerow(to_row(record))
            written += 1
    coverage = _coverage(catalog, segment_id, requested=requested, written=written, truncated=written < requested)
    return ExportReport(
        path=str(target),
        table=table,
        rows_requested=requested,
        rows_written=written,
        dropped=coverage["dropped"],
        gaps=coverage["gaps"],
        truncated=coverage["truncated"],
    )


__all__ = [
    "EVENT_COLUMNS",
    "EXPORT_FORMAT",
    "EXPORT_VERSION",
    "ExportReport",
    "SAMPLE_COLUMNS",
    "export_recording_csv",
    "export_recording_json",
]
