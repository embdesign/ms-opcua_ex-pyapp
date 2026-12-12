"""Recording test helpers (no fixtures here, so tests and subprocesses import them directly).

The durability tests must kill a *process* that is actively recording, so the
recording side runs in a subprocess driven by :mod:`tests.support_recording`
itself (``python tests/support_recording.py --db ... --mode ...``). The driver
imports only the installed package and the stdlib — never the tests package —
so it runs with a bare interpreter.

:func:`verify_recording_file` is the durability witness proof: it opens a
recording read-only and fails loudly on any row without its ``batch`` witness,
any witness whose declared counts do not match the rows it committed, any
stream count that does not match reality, or any closed segment without a
stop time. A process kill must never break these invariants, and no claim of
lossless recording is made anywhere: the proof checks *consistency*, never a
row count the killed process promised.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from opcua_workbench.recording import RecordingStore, ValueSampleRow


class RecordingProofError(AssertionError):
    """A recording file violates its durability contract."""


def _sample(sequence: int, node_id: str) -> ValueSampleRow:
    return ValueSampleRow(
        segment_id=0,
        sequence=sequence,
        node_id=node_id,
        status="Good",
        value_text=str(sequence),
        value_json=str(sequence),
        received_utc="2026-01-01T00:00:00Z",
    )


def _open_read_only(path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10.0)
    connection.row_factory = sqlite3.Row
    return connection


def _committed_count(path: str, table: str) -> int:
    try:
        connection = _open_read_only(path)
    except sqlite3.Error:
        return -1
    try:
        row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()  # noqa: S608
        return int(row[0]) if row is not None else -1
    except sqlite3.Error:
        return -1
    finally:
        connection.close()


def wait_for_committed(path: str, table: str, expected: int, timeout: float = 30.0) -> bool:
    """Poll a committed count through fresh read-only connections (a killed writer never blocks us)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _committed_count(path, table) >= expected:
            return True
        time.sleep(0.02)
    return _committed_count(path, table) >= expected


def verify_recording_file(path: str | Path) -> dict[str, int]:
    """Prove the durability witness over a recording file. Raises RecordingProofError.

    Returns the row counts it observed so callers can assert their own facts.
    """
    path = str(path)
    if not Path(path).exists():
        raise RecordingProofError(f"{path} does not exist")
    connection = _open_read_only(path)
    counts: dict[str, int] = {}
    try:
        for table in ("meta", "segment", "stream", "batch", "value_sample", "gap_record"):
            counts[table] = int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608

        meta = {row["key"]: row["value"] for row in connection.execute("SELECT key, value FROM meta")}
        if meta.get("format") != "opcua-workbench-recording":
            raise RecordingProofError(f"{path}: meta.format is {meta.get('format')!r}")

        orphans = connection.execute(
            "SELECT COUNT(*) FROM value_sample WHERE batch_id IS NULL"
            " OR batch_id NOT IN (SELECT id FROM batch)"
        ).fetchone()[0]
        if orphans:
            raise RecordingProofError(f"{path}: {orphans} value rows without their batch witness")

        for batch in connection.execute("SELECT id, rows, counts_json FROM batch"):
            declared = json.loads(batch["counts_json"])
            if batch["rows"] != sum(declared.values()):
                raise RecordingProofError(
                    f"{path}: batch {batch['id']} declares rows={batch['rows']}"
                    f" but counts_json sums to {sum(declared.values())}"
                )
            for table, expected in declared.items():
                actual = connection.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE batch_id = ?", (batch["id"],)  # noqa: S608
                ).fetchone()[0]
                if actual != expected:
                    raise RecordingProofError(
                        f"{path}: batch {batch['id']} declares {expected} {table} rows but {actual} carry it"
                    )

        for stream in connection.execute("SELECT id, node_id, sample_count FROM stream"):
            actual = connection.execute(
                "SELECT COUNT(*) FROM value_sample WHERE stream_id = ?", (stream["id"],)
            ).fetchone()[0]
            if actual != stream["sample_count"]:
                raise RecordingProofError(
                    f"{path}: stream {stream['id']} ({stream['node_id']}) counts {stream['sample_count']}"
                    f" but {actual} rows reference it"
                )

        segments = connection.execute("SELECT * FROM segment").fetchall()
        if not segments:
            raise RecordingProofError(f"{path}: no segment row")
        for segment in segments:
            if segment["state"] == "closed" and not segment["stopped_utc"]:
                raise RecordingProofError(f"{path}: closed segment {segment['id']} has no stopped_utc")
        return counts
    finally:
        connection.close()


# -- subprocess driver -------------------------------------------------------
# Modes:
#   hold    submit rows, print READY, then sleep forever (the test kills the process)
#   clean   submit rows, close() normally, print CLOSED <state> <rows>


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="recording durability driver")
    parser.add_argument("--db", required=True)
    parser.add_argument("--rows", type=int, default=500)
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--flush-ms", type=float, default=50.0)
    parser.add_argument("--mode", choices=("hold", "clean"), required=True)
    args = parser.parse_args(argv)

    store = RecordingStore(
        args.db,
        session_name="durability",
        endpoint_url="opc.tcp://localhost:4840",
        batch_size=args.batch_size,
        flush_interval_ms=args.flush_ms,
    )
    store.start(name="driver")
    for i in range(args.rows):
        store.submit(_sample(i, f"ns=2;s=T{i % 4}"))

    if args.mode == "clean":
        info = store.close()
        print(f"CLOSED {info.state} {info.samples_written}", flush=True)  # noqa: T201
        return 0

    print("READY", flush=True)
    while True:  # the test kills this process; nothing here may run at exit
        time.sleep(3600)


if __name__ == "__main__":
    sys.exit(main())
