"""Recording schema: one versioned SQLite database, opened in WAL mode.

The schema is created once and identified by the ``meta`` table (``format`` and
``version``), so a recording says what wrote it. Every batch carries its own row
in ``batches``: the durability witness that makes ``committed + dropped ==
offered`` checkable after a crash. A drop is recorded as a ``gaps`` row, never
left silent.

Nothing here imports asyncua or Qt: a recording is a document, not a live client.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

#: Document identity, written into ``meta`` on creation.
FORMAT = "opcua-workbench-recording"
VERSION = 1

#: Bump when the DDL changes; a newer schema is refused by name.
SCHEMA_VERSION = 1

#: Tables of the document, in creation order.
TABLES = (
    "meta",
    "batches",
    "value_samples",
    "events",
    "transitions",
    "audits",
    "gaps",
)

_DDL = (
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        opened_ns INTEGER NOT NULL,
        committed_ns INTEGER NOT NULL,
        rows INTEGER NOT NULL,
        dropped_before INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS value_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id INTEGER NOT NULL REFERENCES batches(id),
        session TEXT NOT NULL,
        node_id TEXT NOT NULL,
        value_text TEXT NOT NULL,
        status TEXT NOT NULL,
        source_ns INTEGER,
        server_ns INTEGER,
        received_ns INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id INTEGER NOT NULL REFERENCES batches(id),
        session TEXT NOT NULL,
        event_type TEXT NOT NULL,
        source_name TEXT NOT NULL,
        source_node TEXT NOT NULL,
        severity INTEGER,
        message TEXT NOT NULL,
        event_ns INTEGER,
        received_ns INTEGER NOT NULL,
        fields TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS transitions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id INTEGER NOT NULL REFERENCES batches(id),
        session TEXT NOT NULL,
        state TEXT NOT NULL,
        endpoint TEXT NOT NULL,
        at_ns INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS audits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id INTEGER NOT NULL REFERENCES batches(id),
        session TEXT NOT NULL,
        operation TEXT NOT NULL,
        outcome TEXT NOT NULL,
        detail TEXT NOT NULL,
        at_ns INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS gaps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at_ns INTEGER NOT NULL,
        dropped INTEGER NOT NULL,
        reason TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS values_by_session ON value_samples(session, received_ns)",
    "CREATE INDEX IF NOT EXISTS events_by_session ON events(session, received_ns)",
    "CREATE INDEX IF NOT EXISTS transitions_by_session ON transitions(session, at_ns)",
    "CREATE INDEX IF NOT EXISTS audits_by_session ON audits(session, at_ns)",
)


def connect(path: Path | str) -> sqlite3.Connection:
    """Open (or create) a recording, applying the WAL pragmas and the schema.

    ``check_same_thread=False`` lets the store hand its connection to the one
    writer thread; the invariant is that only that thread uses it while it runs,
    and the caller closes it only after the thread has joined.
    """
    target = Path(path)
    if str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(target), isolation_level=None, check_same_thread=False)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA foreign_keys=ON")
    for statement in _DDL:
        connection.execute(statement)
    connection.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES ('format', ?)", (FORMAT,)
    )
    connection.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES ('version', ?)", (str(VERSION),)
    )
    connection.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema', ?)", (str(SCHEMA_VERSION),)
    )
    return connection


def open_readonly(path: Path | str) -> sqlite3.Connection:
    """Open a recording for reading only, refusing anything that is not one.

    A reading path must never be a writing path: this opener creates no schema and
    changes no row, so a file that is not a recording (or a database at all) is
    refused as it is instead of being adopted into the format. Callers still run
    :func:`check_document` before trusting what they read.
    """
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"There is no recording at {target}.")
    uri = f"file:{target.resolve().as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True, isolation_level=None)


def meta(connection: sqlite3.Connection) -> dict[str, str]:
    return dict(connection.execute("SELECT key, value FROM meta").fetchall())


def check_document(connection: sqlite3.Connection) -> tuple[str, int]:
    """The document's ``(format, version)``; a newer recording is refused by name."""
    try:
        values = meta(connection)
    except sqlite3.Error as exc:
        # A file without a ``meta`` table (or not a database at all) is refused as
        # it is; reading must never adopt a foreign file into this format.
        raise ValueError(
            "This file is not an OPC UA Workbench recording: it has no recording tables."
        ) from exc
    fmt = values.get("format", "")
    if fmt != FORMAT:
        raise ValueError(f"{fmt or 'this file'} is not an OPC UA Workbench recording.")
    try:
        version = int(values.get("version", "0"))
    except ValueError as exc:
        raise ValueError("The recording's version is not a number.") from exc
    if version > VERSION:
        raise ValueError(
            f"The recording was written by a newer build (version {version}, this build reads "
            f"{VERSION})."
        )
    return fmt, version


__all__ = [
    "FORMAT",
    "SCHEMA_VERSION",
    "TABLES",
    "VERSION",
    "check_document",
    "connect",
    "meta",
    "open_readonly",
]
