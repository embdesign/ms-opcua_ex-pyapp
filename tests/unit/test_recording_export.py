"""Streamed JSON/CSV export of a recording segment, and the secret sentinel.

These tests export files a real :class:`RecordingStore` produced and pin:

* the JSON document is versioned (``format`` + ``version``), carries the
  recording block and an honest ``coverage`` block, and round-trips every
  stored field;
* the CSV header equals the module's column constants, the file is UTF-8 with
  BOM, and the rows match the catalog;
* a run cut at ``max_rows`` is reported as ``coverage.truncated`` — never a
  silent cut;
* a failed export never leaves a half-written target behind;
* the **secret sentinel**: a value registered with
  :func:`opcua_workbench.logging_setup.register_secret` never appears in the
  database bytes, the ``-wal``/``-shm`` sidecars, the JSON export, the CSV
  export or the captured ``LogBus`` output.

Tests are plain functions: ``python_classes = ["*Suite"]`` means a ``Test*``
class is never collected.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import threading
from pathlib import Path

import pytest

from opcua_workbench.errors import ExportError
from opcua_workbench.logging_setup import get_log_bus, register_secret, setup_logging
from opcua_workbench.recording import (
    EVENT_COLUMNS,
    EXPORT_FORMAT,
    EXPORT_VERSION,
    SAMPLE_COLUMNS,
    EventRow,
    RecordingStore,
    ValueSampleRow,
    export_recording_csv,
    export_recording_json,
    open_recording,
)

# The writer-park idiom the store tests already use: a connection class that
# stalls the writer once, at its first batch-witness INSERT, so a bounded queue
# deterministically overflows behind it. Reused here rather than duplicated.
from .test_recording_store import _stalling_factory

UTC = "2026-01-01T00:00:00.000Z"
SENTINEL = "SENTINEL-sup3r-s3cr3t-value"


def _sample(sequence: int, node_id: str = "ns=2;s=Tag", *, value: str = "1.5") -> ValueSampleRow:
    return ValueSampleRow(
        segment_id=0,
        sequence=sequence,
        node_id=node_id,
        status="Good",
        value_text=value,
        value_json=json.dumps(value),
        received_utc=UTC,
        variant_type="Double",
        source_timestamp=UTC,
        server_timestamp=UTC,
    )


def _event(sequence: int, *, message: str = "high limit") -> EventRow:
    return EventRow(
        segment_id=0,
        sequence=sequence,
        received_utc=UTC,
        event_type="AlarmType",
        message=message,
        fields_json=json.dumps({"Message": message}),
    )


def _recorded(tmp_path: Path, *, samples: list[ValueSampleRow], events: list[EventRow] = ()) -> str:
    path = str(tmp_path / "recording.db")
    store = RecordingStore(path, session_name="S1", endpoint_url="opc.tcp://x:4840", batch_size=10)
    store.start(name="shift-A")
    for row in [*samples, *events]:
        assert store.submit(row) is True
    store.close()
    return path


def _segment_id(catalog) -> int:
    return catalog.segments()[0].id


# -- JSON ------------------------------------------------------------------------
def test_json_export_is_a_versioned_document_with_every_field(tmp_path: Path) -> None:
    samples = [_sample(i, node_id=f"ns=2;s=Tag{i % 2}") for i in range(6)]
    events = [_event(0), _event(1, message="low limit")]
    path = _recorded(tmp_path, samples=samples, events=events)
    target = tmp_path / "export.json"
    with open_recording(path) as catalog:
        report = export_recording_json(catalog, _segment_id(catalog), target)
    assert report.rows_written == 6
    assert report.truncated is False
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["format"] == EXPORT_FORMAT
    assert document["version"] == EXPORT_VERSION
    assert document["exported_utc"]
    assert document["recording"]["endpoint_url"] == "opc.tcp://x:4840"
    assert document["recording"]["session_name"] == "S1"
    assert document["recording"]["segment"]["name"] == "shift-A"
    assert document["recording"]["segment"]["state"] == "closed"
    assert [row["sequence"] for row in document["samples"]] == [0, 1, 2, 3, 4, 5]
    first = document["samples"][0]
    assert first["node_id"] == "ns=2;s=Tag0"
    assert json.loads(first["value_json"]) == "1.5"
    assert first["value_text"] == "1.5"
    assert first["status"] == "Good"
    assert first["received_utc"] == UTC
    assert first["truncated"] is False
    assert first["batch_id"] is not None
    assert [row["message"] for row in document["events"]] == ["high limit", "low limit"]
    coverage = document["coverage"]
    assert coverage == {
        "rows_requested": 6,
        "rows_written": 6,
        "dropped": 0,
        "gaps": 0,
        "truncated": False,
    }


def test_json_export_without_events_omits_the_events_key(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(0)])
    target = tmp_path / "samples-only.json"
    with open_recording(path) as catalog:
        export_recording_json(catalog, _segment_id(catalog), target, include_events=False)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert "events" not in document
    assert len(document["samples"]) == 1


def test_json_export_of_an_empty_segment_is_valid_json(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[])
    target = tmp_path / "empty.json"
    with open_recording(path) as catalog:
        report = export_recording_json(catalog, _segment_id(catalog), target)
    assert report.rows_written == 0
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["samples"] == []
    assert document["events"] == []
    assert document["coverage"]["rows_written"] == 0


def test_a_row_cut_is_reported_as_truncated_never_silent(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(i) for i in range(25)])
    target = tmp_path / "cut.json"
    with open_recording(path) as catalog:
        report = export_recording_json(catalog, _segment_id(catalog), target, max_rows=10)
    assert report.rows_written == 10
    assert report.rows_requested == 25
    assert report.truncated is True
    document = json.loads(target.read_text(encoding="utf-8"))
    assert len(document["samples"]) == 10
    assert document["coverage"]["truncated"] is True
    assert "export limit" in report.summary_text()


def test_coverage_names_drops_and_gaps_the_store_persisted(tmp_path: Path) -> None:
    """The coverage block reports the drops and gaps the store actually persisted.

    The writer is parked at its first batch commit (the shared stalling connection
    factory, the same idiom the store tests use) so the bounded queue
    deterministically overflows while the writer is stuck. Without the park, a
    writer on a fast host drains the queue faster than the loop fills it and no
    drop happens at all, so the drops this test is about would never exist.
    """
    path = str(tmp_path / "recording.db")
    release = threading.Event()
    block = threading.Event()
    factory = _stalling_factory("INSERT INTO batch", block, release)
    # A small batch so the writer reaches its first commit (and the park) before
    # it can drain the queue; a queue the parked writer cannot keep up with.
    store = RecordingStore(
        path,
        session_name="S1",
        queue_capacity=1_000,
        batch_size=200,
        flush_interval_ms=10_000,
        connection_factory=factory,
    )
    store.start(name="shift-A")
    accepted = sum(1 for i in range(3_000) if store.submit(_sample(i)))
    assert block.wait(5.0), "the writer never reached its first batch"
    release.set()
    info = store.close(timeout=15.0)
    assert accepted < 3_000, "the queue must have overflowed for this test to mean anything"
    assert info.dropped_total == 3_000 - accepted

    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        target = tmp_path / "gaps.json"
        report = export_recording_json(catalog, segment_id, target)
    assert report.gaps >= 1
    assert report.dropped == 3_000 - accepted
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["coverage"]["gaps"] >= 1
    assert document["coverage"]["dropped"] == 3_000 - accepted
    assert document["coverage"]["rows_written"] == accepted


# -- CSV ---------------------------------------------------------------------------
def test_csv_header_equals_the_column_constants(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(0)], events=[_event(0)])
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        samples_csv = tmp_path / "samples.csv"
        events_csv = tmp_path / "events.csv"
        export_recording_csv(catalog, segment_id, samples_csv)
        export_recording_csv(catalog, segment_id, events_csv, table="event_record")
    for file, columns in ((samples_csv, SAMPLE_COLUMNS), (events_csv, EVENT_COLUMNS)):
        raw = file.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), f"{file.name} must carry the UTF-8 BOM"
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")))
        assert next(reader) == list(columns)


def test_csv_rows_match_the_catalog(tmp_path: Path) -> None:
    samples = [_sample(i, node_id=f"ns=2;s=Tag{i % 2}") for i in range(6)]
    path = _recorded(tmp_path, samples=samples)
    target = tmp_path / "samples.csv"
    with open_recording(path) as catalog:
        report = export_recording_csv(catalog, _segment_id(catalog), target)
    assert report.rows_written == 6
    rows = list(csv.DictReader(io.StringIO(target.read_text(encoding="utf-8-sig"))))
    assert [row["sequence"] for row in rows] == ["0", "1", "2", "3", "4", "5"]
    assert [row["node_id"] for row in rows] == ["ns=2;s=Tag0", "ns=2;s=Tag1"] * 3
    assert rows[0]["status"] == "Good"
    assert json.loads(rows[0]["value_json"]) == "1.5"
    assert rows[0]["truncated"] == "false"


def test_csv_export_honours_the_node_filter_and_window(tmp_path: Path) -> None:
    rows = [
        ValueSampleRow(
            segment_id=0,
            sequence=i,
            node_id="ns=2;s=Keep" if i % 2 else "ns=2;s=Drop",
            status="Good",
            value_text=str(i),
            value_json=str(i),
            received_utc=f"2026-01-01T00:00:0{i % 10}.000Z",
        )
        for i in range(6)
    ]
    path = _recorded(tmp_path, samples=rows)
    target = tmp_path / "filtered.csv"
    with open_recording(path) as catalog:
        report = export_recording_csv(
            catalog,
            _segment_id(catalog),
            target,
            node_ids=("ns=2;s=Keep",),
            since="2026-01-01T00:00:03.000Z",
        )
    written = list(csv.DictReader(io.StringIO(target.read_text(encoding="utf-8-sig"))))
    assert all(row["node_id"] == "ns=2;s=Keep" for row in written)
    # Keep rows are sequences 1, 3, 5; the inclusive window from 00:00:03 keeps 3 and 5.
    assert report.rows_written == len(written) == 2
    assert [row["sequence"] for row in written] == ["3", "5"]


def test_an_unsupported_table_is_refused(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(0)])
    with open_recording(path) as catalog, pytest.raises(ExportError, match="Unsupported recording export table"):
        export_recording_csv(catalog, _segment_id(catalog), tmp_path / "x.csv", table="segment")


def test_a_failed_export_never_leaves_a_half_written_target(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(i) for i in range(5)])
    target = tmp_path / "nested" / "deep" / "export.json"
    # Pre-create the parent as a file so the export cannot write through it.
    target.parent.parent.write_text("blocked", encoding="utf-8")
    with open_recording(path) as catalog, pytest.raises(ExportError):
        export_recording_json(catalog, _segment_id(catalog), target)
    assert not target.exists()
    assert not list(target.parent.parent.parent.glob(".export.json.tmp*"))


# -- the secret sentinel ---------------------------------------------------------------
def test_a_registered_secret_never_reaches_the_file_the_sidecars_or_the_exports(
    tmp_path: Path,
) -> None:
    """The storage-side half of "credentials are memory-only".

    A value registered via ``register_secret`` must be gone before the row is
    queued, so it can appear in none of the artifacts a recording produces.
    """
    setup_logging("DEBUG")
    bus = get_log_bus()
    bus.clear()
    register_secret(SENTINEL)

    path = str(tmp_path / "recording.db")
    store = RecordingStore(path, session_name="S1", endpoint_url="opc.tcp://x:4840", batch_size=5)
    store.start(name="shift-A")
    assert store.submit(_sample(0, value=f"value with {SENTINEL} inside")) is True
    assert store.submit(_event(0, message=f"alarm mentions {SENTINEL}")) is True
    # A log line that embeds the sentinel must be redacted on the bus too.
    logging.getLogger("recording-sentinel-test").warning("captured %s", SENTINEL)
    store.close()

    # The database bytes and any sidecar must be sentinel-free.
    for candidate in (path, path + "-wal", path + "-shm"):
        if os.path.exists(candidate):
            assert SENTINEL.encode() not in Path(candidate).read_bytes(), candidate

    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        samples = catalog.samples(segment_id)
        events = catalog.events(segment_id)
        assert samples and SENTINEL not in samples[0].value_text
        assert events and SENTINEL not in events[0].message
        json_target = tmp_path / "export.json"
        csv_target = tmp_path / "export.csv"
        export_recording_json(catalog, segment_id, json_target)
        export_recording_csv(catalog, segment_id, csv_target)
        export_recording_csv(catalog, segment_id, csv_target.with_suffix(".events.csv"), table="event_record")
    assert SENTINEL not in json_target.read_text(encoding="utf-8")
    assert SENTINEL not in csv_target.read_text(encoding="utf-8-sig")
    assert SENTINEL not in csv_target.with_suffix(".events.csv").read_text(encoding="utf-8-sig")

    lines = bus.snapshot()
    assert any("recording-sentinel-test" in line for line in lines)
    assert all(SENTINEL not in line for line in lines)
    bus.clear()
