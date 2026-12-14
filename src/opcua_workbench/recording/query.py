"""Read-only queries over a finished or running recording.

A recording is opened here for reading only, and the connection is always closed
again. Nothing in this module contacts a server, and nothing writes: replay and
offline analysis must never construct a client.
"""

from __future__ import annotations

from pathlib import Path

from .schema import check_document, connect


def gap_rows(path: Path | str) -> list[tuple[int, int, str]]:
    """Every ``(at_ns, dropped, reason)`` gap row, oldest first."""
    connection = connect(path)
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


def row_counts(path: Path | str) -> dict[str, int]:
    """Rows per table, for an honest summary of what a recording holds."""
    connection = connect(path)
    try:
        check_document(connection)
        return {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in ("batches", "value_samples", "events", "transitions", "audits", "gaps")
        }
    finally:
        connection.close()


__all__ = ["gap_rows", "row_counts"]
