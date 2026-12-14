"""Read-only queries over a finished or running recording.

A recording is opened here for reading only — through
:func:`opcua_workbench.recording.schema.open_readonly`, which creates nothing and
changes nothing — and the connection is always closed again. Nothing in this
module contacts a server, and nothing writes: replay and offline analysis must
never construct a client, and a file that is not a recording is refused instead of
being adopted into the format.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from pathlib import Path

from .. import defaults
from .records import ValueRow
from .schema import check_document, open_readonly


def gap_rows(path: Path | str) -> list[tuple[int, int, str]]:
    """Every ``(at_ns, dropped, reason)`` gap row, oldest first."""
    connection = open_readonly(path)
    try:
        check_document(connection)
        return [
            (int(at), int(dropped), str(reason))
            for at, dropped, reason in connection.execute(
                "SELECT at_ns, dropped, reason FROM gaps ORDER BY id"
            ).fetchall()
        ]
    finally:
        connection.close()


def iter_value_rows(
    path: Path | str,
    *,
    sessions: Iterable[str] | None = None,
    nodes: Iterable[str] | None = None,
) -> Iterator[ValueRow]:
    """Stream stored value rows in receive order, one row at a time.

    The connection is opened read-only, the rows are fetched in bounded chunks and
    the connection is closed when the generator is exhausted or closed. Nothing is
    held in memory but one chunk, so an export of a large recording streams.
    """
    wanted_sessions = tuple(dict.fromkeys(sessions or ()))
    wanted_nodes = tuple(dict.fromkeys(nodes or ()))
    clauses: list[str] = []
    parameters: list[object] = []
    for column, values in (("session", wanted_sessions), ("node_id", wanted_nodes)):
        if values:
            clauses.append(f"{column} IN ({', '.join('?' for _ in values)})")
            parameters.extend(values)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    connection = open_readonly(path)
    try:
        check_document(connection)
        cursor = connection.execute(
            "SELECT session, node_id, value_text, status, source_ns, server_ns, received_ns"
            f" FROM value_samples{where} ORDER BY received_ns, id",
            tuple(parameters),
        )
        while True:
            chunk = cursor.fetchmany(500)
            if not chunk:
                return
            for row in chunk:
                yield _value_row(row)
    finally:
        connection.close()


def _optional_int(value: object) -> int | None:
    """A nullable integer column as ``int | None`` (a missing value stays missing)."""
    if value is None:
        return None
    return int(str(value))


def _value_row(row: tuple[object, ...]) -> ValueRow:
    session, node_id, value_text, status, source_ns, server_ns, received_ns = row
    return ValueRow(
        session=str(session),
        node_id=str(node_id),
        value_text=str(value_text),
        received_ns=int(str(received_ns)),
        status=str(status),
        source_ns=_optional_int(source_ns),
        server_ns=_optional_int(server_ns),
    )


def value_rows(
    path: Path | str,
    *,
    sessions: Iterable[str] | None = None,
    nodes: Iterable[str] | None = None,
    limit: int = defaults.RECORDING_MAX_REPLAY_ROWS,
) -> tuple[list[ValueRow], bool]:
    """Stored value rows in receive order, bounded, with a truncation flag.

    ``limit`` is a hard bound (``limit + 1`` rows are read so truncation is a
    fact, not a guess), and the caller is told when the bound was hit instead of
    being handed a silently shortened recording.
    """
    wanted_sessions = tuple(dict.fromkeys(sessions or ()))
    wanted_nodes = tuple(dict.fromkeys(nodes or ()))
    clauses: list[str] = []
    parameters: list[object] = []
    for column, values in (("session", wanted_sessions), ("node_id", wanted_nodes)):
        if values:
            clauses.append(f"{column} IN ({', '.join('?' for _ in values)})")
            parameters.extend(values)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    bound = max(1, int(limit))
    connection = open_readonly(path)
    try:
        check_document(connection)
        fetched = connection.execute(
            "SELECT session, node_id, value_text, status, source_ns, server_ns, received_ns"
            f" FROM value_samples{where} ORDER BY received_ns, id LIMIT ?",
            (*parameters, bound + 1),
        ).fetchall()
    finally:
        connection.close()
    rows = [_value_row(row) for row in fetched]
    return rows[:bound], len(rows) > bound
def row_counts(path: Path | str) -> dict[str, int]:
    """Rows per table, for an honest summary of what a recording holds."""
    connection = open_readonly(path)
    try:
        check_document(connection)
        return {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in ("batches", "value_samples", "events", "transitions", "audits", "gaps")
        }
    finally:
        connection.close()


__all__ = ["gap_rows", "iter_value_rows", "row_counts", "value_rows"]
