"""Streamed export of a recording, with a coverage block that names what it holds.

An export never loads the recording into memory: it reads rows one at a time
through :func:`opcua_workbench.recording.query.iter_value_rows` and writes them as
it goes. Every export starts with a **coverage block** — the identity of the
document it came from, the sessions and nodes inside, the time span, the row
counts, and every gap the recording itself recorded. A gap is evidence that rows
were lost before they were stored, so an export that hid it would look complete
when it is not.

The block is written first, so it is computed from the file **before** the rows are
streamed. If the recording is still being written and grows meanwhile, the export
says that the numbers differ instead of quietly disagreeing with itself.

Nothing here contacts a server. A recording is a document, and an export is a
smaller document made from it.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .query import gap_rows, iter_value_rows, row_counts
from .records import ValueRow
from .schema import check_document, open_readonly

#: Identity of an export document (distinct from the recording it came from).
EXPORT_FORMAT = "opcua-workbench-recording-export"
EXPORT_VERSION = 1

#: Columns of the streamed CSV, in order.
CSV_COLUMNS = ("session", "node_id", "value_text", "status", "source_ns", "server_ns", "received_ns")

#: CSV exports start their coverage block with this prefix.
COMMENT_PREFIX = "#"


@dataclass(frozen=True, slots=True)
class Coverage:
    """What an export contains, stated rather than implied."""

    source_format: str
    source_version: int
    sessions: tuple[str, ...]
    nodes: tuple[str, ...]
    first_ns: int | None
    last_ns: int | None
    value_rows: int
    source_value_rows: int
    counts: dict[str, int] = field(default_factory=dict)
    gaps: tuple[tuple[int, int, str], ...] = ()
    truncated: bool = False

    @property
    def dropped(self) -> int:
        return sum(dropped for _at, dropped, _reason in self.gaps)

    @property
    def grew_while_exporting(self) -> bool:
        return self.value_rows != self.source_value_rows

    @property
    def span_ns(self) -> int | None:
        if self.first_ns is None or self.last_ns is None:
            return None
        return self.last_ns - self.first_ns

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_format": self.source_format,
            "source_version": self.source_version,
            "sessions": list(self.sessions),
            "nodes": list(self.nodes),
            "first_ns": self.first_ns,
            "last_ns": self.last_ns,
            "span_ns": self.span_ns,
            "value_rows": self.value_rows,
            "source_value_rows": self.source_value_rows,
            "table_counts": dict(self.counts),
            "gaps": [
                {"at_ns": at, "dropped": dropped, "reason": reason}
                for at, dropped, reason in self.gaps
            ],
            "dropped_rows": self.dropped,
            "truncated": self.truncated,
            "claims": [
                "values are the text the producer stored, before any GUI truncation",
                "gap rows are the recording's own evidence of lost rows and are never omitted",
                "an empty answer is exported as empty; nothing is inferred from absence",
            ],
        }

    def describe(self) -> str:
        """One honest paragraph for a page's status line."""
        parts = [f"{self.value_rows} value row(s)"]
        if self.sessions:
            parts.append(f"from {len(self.sessions)} session(s)")
        if self.span_ns is not None:
            parts.append(f"over {self.span_ns / 1e9:.3f} s")
        if self.grew_while_exporting:
            parts.append(
                f"the recording changed while exporting: {self.value_rows} of "
                f"{self.source_value_rows} row(s) were written"
            )
        if self.dropped:
            parts.append(
                f"{self.dropped} row(s) were dropped by the recording in {len(self.gaps)} gap(s) "
                "and are not in this export"
            )
        if self.truncated:
            parts.append(f"the export was bounded to the first {self.value_rows} row(s)")
        return "; ".join(parts) + "."


@dataclass(frozen=True, slots=True)
class ExportResult:
    """The written document and the coverage it declared."""

    path: Path
    format: str
    rows: int
    coverage: Coverage


def _where(sessions: Iterable[str], nodes: Iterable[str]) -> tuple[str, tuple[Any, ...]]:
    clauses: list[str] = []
    parameters: list[Any] = []
    for column, values in (("session", tuple(dict.fromkeys(sessions))), ("node_id", tuple(dict.fromkeys(nodes)))):
        if values:
            clauses.append(f"{column} IN ({', '.join('?' for _ in values)})")
            parameters.extend(values)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, tuple(parameters)


def _distinct(connection, column: str, where: str, parameters: tuple[Any, ...]) -> tuple[str, ...]:
    rows = connection.execute(
        f"SELECT DISTINCT {column} FROM value_samples{where} ORDER BY {column}", parameters
    ).fetchall()
    return tuple(str(value) for (value,) in rows)


def _span(
    connection, where: str, parameters: tuple[Any, ...], exported: int
) -> tuple[int | None, int | None]:
    """The receive-time span of the first ``exported`` rows, without reading them all."""
    if exported <= 0:
        return None, None
    first = connection.execute(
        f"SELECT received_ns FROM value_samples{where} ORDER BY received_ns, id LIMIT 1",
        parameters,
    ).fetchone()
    last = connection.execute(
        f"SELECT received_ns FROM value_samples{where} ORDER BY received_ns, id LIMIT 1 OFFSET ?",
        (*parameters, exported - 1),
    ).fetchone()
    return (
        None if first is None else int(first[0]),
        None if last is None else int(last[0]),
    )


def _coverage(
    path: Path | str,
    sessions: tuple[str, ...],
    nodes: tuple[str, ...],
    limit: int | None,
) -> Coverage:
    """The block an export declares, computed before a single row is streamed."""
    where, parameters = _where(sessions, nodes)
    connection = open_readonly(path)
    try:
        source_format, source_version = check_document(connection)
        total = int(
            connection.execute(f"SELECT COUNT(*) FROM value_samples{where}", parameters).fetchone()[0]
        )
        exported = total if limit is None else min(total, max(1, int(limit)))
        first_ns, last_ns = _span(connection, where, parameters, exported)
        found_sessions = _distinct(connection, "session", where, parameters)
        found_nodes = _distinct(connection, "node_id", where, parameters)
    finally:
        connection.close()
    return Coverage(
        source_format=source_format,
        source_version=source_version,
        sessions=found_sessions,
        nodes=found_nodes,
        first_ns=first_ns,
        last_ns=last_ns,
        value_rows=exported,
        source_value_rows=total,
        counts=row_counts(path),
        gaps=tuple(gap_rows(path)),
        truncated=exported < total,
    )


def _stream(
    path: Path | str,
    coverage: Coverage,
    sessions: tuple[str, ...],
    nodes: tuple[str, ...],
    written: list[int],
) -> Iterator[ValueRow]:
    """Stream the rows, counting them, and never past the bound the block declared."""
    for row in iter_value_rows(path, sessions=sessions, nodes=nodes):
        if written[0] >= coverage.value_rows:
            return
        written[0] += 1
        yield row


def _result(target: Path, coverage: Coverage, written: int, limit: int | None) -> ExportResult:
    """The coverage as written, with the count that actually reached the file."""
    final = Coverage(
        source_format=coverage.source_format,
        source_version=coverage.source_version,
        sessions=coverage.sessions,
        nodes=coverage.nodes,
        first_ns=coverage.first_ns,
        last_ns=coverage.last_ns,
        value_rows=written,
        source_value_rows=coverage.source_value_rows,
        counts=dict(coverage.counts),
        gaps=coverage.gaps,
        truncated=coverage.truncated or (limit is not None and coverage.source_value_rows > written),
    )
    return ExportResult(path=target, format=EXPORT_FORMAT, rows=written, coverage=final)


def export_json(
    path: Path | str,
    target: Path | str,
    *,
    sessions: Iterable[str] | None = None,
    nodes: Iterable[str] | None = None,
    limit: int | None = None,
) -> ExportResult:
    """Write a streamed JSON export: the coverage block, then the rows."""
    chosen_sessions = tuple(dict.fromkeys(sessions or ()))
    chosen_nodes = tuple(dict.fromkeys(nodes or ()))
    coverage = _coverage(path, chosen_sessions, chosen_nodes, limit)
    destination = Path(target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    written = [0]
    with destination.open("w", encoding="utf-8") as handle:
        handle.write("{\n")
        handle.write(f'  "format": {json.dumps(EXPORT_FORMAT)},\n')
        handle.write(f'  "version": {EXPORT_VERSION},\n')
        handle.write('  "coverage": ')
        handle.write(json.dumps(coverage.as_dict(), indent=2).replace("\n", "\n  "))
        handle.write(',\n  "rows": [')
        first = True
        for row in _stream(path, coverage, chosen_sessions, chosen_nodes, written):
            handle.write("" if first else ",")
            handle.write("\n    ")
            handle.write(json.dumps(_row_dict(row), sort_keys=True))
            first = False
        handle.write("\n  ]\n}\n")
    return _result(destination, coverage, written[0], limit)


def export_csv(
    path: Path | str,
    target: Path | str,
    *,
    sessions: Iterable[str] | None = None,
    nodes: Iterable[str] | None = None,
    limit: int | None = None,
) -> ExportResult:
    """Write a streamed CSV export, with the coverage block as ``#`` lines.

    A reader that skips ``#`` lines sees a plain table whose columns are named on the
    first non-comment line. The coverage is printed rather than omitted, because a
    CSV of values with hidden gaps would look complete.
    """
    chosen_sessions = tuple(dict.fromkeys(sessions or ()))
    chosen_nodes = tuple(dict.fromkeys(nodes or ()))
    coverage = _coverage(path, chosen_sessions, chosen_nodes, limit)
    destination = Path(target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    written = [0]
    with destination.open("w", encoding="utf-8", newline="") as handle:
        for line in coverage_lines(coverage):
            handle.write(f"{COMMENT_PREFIX} {line}\n")
        writer = csv.writer(handle)
        writer.writerow(CSV_COLUMNS)
        for row in _stream(path, coverage, chosen_sessions, chosen_nodes, written):
            writer.writerow(_row_tuple(row))
    return _result(destination, coverage, written[0], limit)


def coverage_lines(coverage: Coverage) -> list[str]:
    """The coverage block of a CSV export, one fact per line (no ``#`` prefix)."""
    lines = [
        f"format: {EXPORT_FORMAT}",
        f"version: {EXPORT_VERSION}",
        f"source: {coverage.source_format} v{coverage.source_version}",
        f"source value rows: {coverage.source_value_rows}",
        f"exported value rows: {coverage.value_rows}",
        "source tables: "
        + ", ".join(f"{table}={count}" for table, count in sorted(coverage.counts.items())),
        f"sessions: {', '.join(coverage.sessions) if coverage.sessions else '(none)'}",
        f"nodes: {len(coverage.nodes)}",
    ]
    if coverage.span_ns is not None:
        lines.append(f"span_ns: {coverage.span_ns}")
    for at, dropped, reason in coverage.gaps:
        lines.append(f"gap at {at}: {dropped} row(s) dropped ({reason})")
    if coverage.dropped:
        lines.append(
            f"{coverage.dropped} row(s) the recording dropped are not in this file; "
            "an export cannot show what was never stored"
        )
    if coverage.truncated:
        lines.append(f"bounded export: only the first {coverage.value_rows} row(s) were written")
    if coverage.grew_while_exporting:
        lines.append(
            f"the recording changed while exporting: {coverage.value_rows} of "
            f"{coverage.source_value_rows} row(s) were written"
        )
    return lines


def _row_dict(row: ValueRow) -> dict[str, Any]:
    return {
        "session": row.session,
        "node_id": row.node_id,
        "value_text": row.value_text,
        "status": row.status,
        "source_ns": row.source_ns,
        "server_ns": row.server_ns,
        "received_ns": row.received_ns,
    }


def _row_tuple(row: ValueRow) -> tuple[Any, ...]:
    return (
        row.session,
        row.node_id,
        row.value_text,
        row.status,
        "" if row.source_ns is None else row.source_ns,
        "" if row.server_ns is None else row.server_ns,
        row.received_ns,
    )


__all__ = [
    "COMMENT_PREFIX",
    "CSV_COLUMNS",
    "EXPORT_FORMAT",
    "EXPORT_VERSION",
    "Coverage",
    "ExportResult",
    "coverage_lines",
    "export_csv",
    "export_json",
]
