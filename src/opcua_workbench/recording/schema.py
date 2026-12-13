"""The recording database schema: DDL, PRAGMAs and column-name constants.

One recording file is one SQLite database in WAL mode. The schema is versioned
through the ``meta`` table (``format`` + ``version``); a file written by a
newer build is refused rather than half-read.

The ``batch`` table is the **durability witness**: every committed transaction
inserts its rows *and* its own batch row inside the same ``BEGIN IMMEDIATE``,
and every recorded row carries the ``batch_id`` of the batch that committed it.
A reader can therefore prove that each recorded batch holds exactly the rows it
declares (``rows`` equals the sum of ``counts_json``, and each table's count
matches the rows carrying that ``batch_id``), that no row exists without its
witness, and that a missing batch is a reported gap rather than a silent hole.
"""

from __future__ import annotations

#: The schema version this build writes and reads.
SCHEMA_VERSION = 1
#: The lowest schema version this build still reads.
SCHEMA_FIRST_VERSION = 1

#: The ``meta`` key holding the document format.
META_FORMAT_KEY = "format"
#: The ``meta`` key holding the schema version.
META_VERSION_KEY = "version"

#: PRAGMAs applied to the writer connection, in order. ``synchronous=NORMAL``
#: is deliberate: WAL + NORMAL still guarantees that a committed batch survives
#: a *process* kill (which is what the durability test proves); it does not
#: promise survival of a power loss, and no such claim is made anywhere.
#: ``wal_autocheckpoint`` is raised well above SQLite's 1000-page default: the
#: default folds the WAL back into the main file every ~1000 pages, and on this
#: host each such checkpoint stalls a commit for 30–47 ms, which drags the
#: writer's sustained rate below the design target. Committed rows always live
#: in the WAL (that is the process-kill guarantee), so deferring the checkpoint
#: changes throughput only, never durability; ``close()`` still runs an
#: explicit ``wal_checkpoint(TRUNCATE)``.
WRITER_PRAGMAS: tuple[tuple[str, str], ...] = (
    ("journal_mode", "WAL"),
    ("synchronous", "NORMAL"),
    ("busy_timeout", "5000"),
    ("foreign_keys", "ON"),
    ("temp_store", "MEMORY"),
    ("journal_size_limit", "4194304"),
    ("cache_size", "-8192"),
    ("wal_autocheckpoint", "10000"),
)

#: PRAGMAs applied to a read-only connection opened through ``open_recording``.
READER_PRAGMAS: tuple[tuple[str, str], ...] = (
    ("busy_timeout", "5000"),
    ("query_only", "ON"),
)

DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS segment (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        endpoint_url TEXT NOT NULL DEFAULT '',
        session_name TEXT NOT NULL DEFAULT '',
        started_utc TEXT NOT NULL,
        stopped_utc TEXT,
        state TEXT NOT NULL,
        close_reason TEXT NOT NULL DEFAULT '',
        config_json TEXT NOT NULL DEFAULT '{}',
        samples_written INTEGER NOT NULL DEFAULT 0,
        events_written INTEGER NOT NULL DEFAULT 0,
        dropped_total INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS stream (
        id INTEGER PRIMARY KEY,
        segment_id INTEGER NOT NULL REFERENCES segment(id),
        node_id TEXT NOT NULL,
        first_seen_utc TEXT,
        last_seen_utc TEXT,
        sample_count INTEGER NOT NULL DEFAULT 0,
        dropped_count INTEGER NOT NULL DEFAULT 0,
        UNIQUE (segment_id, node_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS value_sample (
        id INTEGER PRIMARY KEY,
        batch_id INTEGER REFERENCES batch(id),
        segment_id INTEGER NOT NULL REFERENCES segment(id),
        stream_id INTEGER NOT NULL REFERENCES stream(id),
        sequence INTEGER NOT NULL,
        node_id TEXT NOT NULL,
        status TEXT NOT NULL,
        variant_type TEXT,
        value_json TEXT,
        value_text TEXT NOT NULL DEFAULT '',
        source_timestamp TEXT,
        server_timestamp TEXT,
        received_utc TEXT NOT NULL,
        truncated INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS event_record (
        id INTEGER PRIMARY KEY,
        batch_id INTEGER REFERENCES batch(id),
        segment_id INTEGER NOT NULL REFERENCES segment(id),
        sequence INTEGER NOT NULL,
        event_type TEXT NOT NULL DEFAULT '',
        event_type_id TEXT NOT NULL DEFAULT '',
        source_node TEXT NOT NULL DEFAULT '',
        source_name TEXT NOT NULL DEFAULT '',
        severity INTEGER,
        message TEXT NOT NULL DEFAULT '',
        time_utc TEXT,
        receive_time_utc TEXT,
        event_id TEXT NOT NULL DEFAULT '',
        condition_node_id TEXT NOT NULL DEFAULT '',
        fields_json TEXT NOT NULL DEFAULT '{}',
        received_utc TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS connection_record (
        id INTEGER PRIMARY KEY,
        batch_id INTEGER REFERENCES batch(id),
        segment_id INTEGER NOT NULL REFERENCES segment(id),
        state TEXT NOT NULL,
        previous_state TEXT,
        detail TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT '',
        observed_utc TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_record (
        id INTEGER PRIMARY KEY,
        batch_id INTEGER REFERENCES batch(id),
        segment_id INTEGER NOT NULL REFERENCES segment(id),
        kind TEXT NOT NULL,
        operation TEXT NOT NULL,
        target TEXT NOT NULL DEFAULT '',
        outcome TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        authority TEXT NOT NULL DEFAULT '',
        requested_utc TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS gap_record (
        id INTEGER PRIMARY KEY,
        batch_id INTEGER REFERENCES batch(id),
        segment_id INTEGER NOT NULL REFERENCES segment(id),
        stream_id INTEGER REFERENCES stream(id),
        kind TEXT NOT NULL,
        first_sequence INTEGER,
        last_sequence INTEGER,
        dropped_count INTEGER NOT NULL,
        reason TEXT NOT NULL,
        detected_utc TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS batch (
        id INTEGER PRIMARY KEY,
        segment_id INTEGER NOT NULL REFERENCES segment(id),
        committed_utc TEXT NOT NULL,
        rows INTEGER NOT NULL,
        counts_json TEXT NOT NULL DEFAULT '{}',
        first_id INTEGER,
        last_id INTEGER
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_value_segment_time ON value_sample (segment_id, received_utc)",
    "CREATE INDEX IF NOT EXISTS idx_value_stream_time ON value_sample (segment_id, node_id, received_utc)",
    "CREATE INDEX IF NOT EXISTS idx_event_segment_time ON event_record (segment_id, received_utc)",
    "CREATE INDEX IF NOT EXISTS idx_connection_segment_time ON connection_record (segment_id, observed_utc)",
    "CREATE INDEX IF NOT EXISTS idx_audit_segment ON audit_record (segment_id)",
    "CREATE INDEX IF NOT EXISTS idx_gap_segment ON gap_record (segment_id)",
    "CREATE INDEX IF NOT EXISTS idx_stream_segment ON stream (segment_id)",
    "CREATE INDEX IF NOT EXISTS idx_batch_segment ON batch (segment_id)",
)

#: Tables that hold recorded rows, in the order a batch inserts them. The
#: ``batch`` witness row is written last inside the same transaction.
ROW_TABLES: tuple[str, ...] = (
    "value_sample",
    "event_record",
    "connection_record",
    "audit_record",
    "gap_record",
)
