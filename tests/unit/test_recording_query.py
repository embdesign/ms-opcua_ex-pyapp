"""The read-only catalog: reopen a recording and read every table back.

These tests drive :func:`open_recording` against files a real
:class:`RecordingStore` produced — no Qt, no server, no asyncio. They pin:

* a field-by-field round trip for every table (write → close → read back);
* the document gate: a foreign file, a non-database, a newer version or a
  missing file is refused before any row is read;
* bounded paging: ``limit`` is clamped to ``MAX_RECORDING_QUERY_ROWS``,
  ``offset`` pages without repeats or gaps, ``since``/``until`` filter on the
  receive time and ``node_ids`` selects only the wanted streams;
* the trend is built by ``trend.py`` from the stored values (skips counted,
  ``time_based`` only when every point has a timestamp);
* reading never writes: the file's mtime cannot move and no sidecar appears.

Tests are plain functions: ``python_classes = ["*Suite"]`` means a ``Test*``
class is never collected.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from opcua_workbench.defaults import MAX_RECORDING_QUERY_ROWS
from opcua_workbench.errors import RecordingError, RecordingFormatError
from opcua_workbench.recording import (
    AuditRow,
    ConnectionRow,
    EventRow,
    GapRow,
    RecordingStore,
    ValueSampleRow,
    open_recording,
)
from opcua_workbench.recording import query as query_module

BASE = datetime(2026, 1, 1, tzinfo=UTC)
UTC = "2026-01-01T00:00:00.000Z"


def _sample(sequence: int, node_id: str = "ns=2;s=Tag", *, value: str = "1.5", received: str = UTC) -> ValueSampleRow:
    return ValueSampleRow(
        segment_id=0,
        sequence=sequence,
        node_id=node_id,
        status="Good",
        value_text=value,
        value_json=json.dumps(value),
        received_utc=received,
        variant_type="Double",
        source_timestamp=received,
        server_timestamp=received,
    )


def _recorded(tmp_path: Path, *, samples: list[ValueSampleRow], extras: list[object] = ()) -> str:
    """Write one closed recording with ``samples`` plus one row of each other table."""
    path = str(tmp_path / "recording.db")
    store = RecordingStore(path, session_name="S1", endpoint_url="opc.tcp://x:4840", batch_size=10)
    store.start(name="shift-A")
    for row in samples:
        assert store.submit(row) is True
    for row in extras:
        assert store.submit(row) is True  # type: ignore[arg-type]
    store.close()
    return path


def _segment_id(catalog) -> int:
    segments = catalog.segments()
    assert segments, "the recording must have a segment"
    return segments[0].id


# -- round trip ----------------------------------------------------------------
def test_every_table_round_trips_field_by_field(tmp_path: Path) -> None:
    samples = [_sample(i, node_id=f"ns=2;s=Tag{i % 2}") for i in range(6)]
    extras: list[object] = [
        EventRow(
            segment_id=0,
            sequence=1,
            received_utc=UTC,
            event_type="AlarmType",
            event_type_id="ns=3;i=5001",
            source_node="ns=2;s=Src",
            source_name="Source",
            severity=700,
            message="high limit",
            time_utc=UTC,
            receive_time_utc=UTC,
            event_id="abc",
            condition_node_id="ns=2;s=Cond",
            fields_json=json.dumps({"Severity": 700}),
        ),
        ConnectionRow(segment_id=0, state="connected", observed_utc=UTC, previous_state="disconnected", detail="ok", source="page"),
        AuditRow(
            segment_id=0,
            kind="functional-tests",
            operation="protocol.read",
            outcome="passed",
            requested_utc=UTC,
            target="ns=2;s=Tag",
            detail="read once",
            authority="",
        ),
        GapRow(segment_id=0, kind="backpressure", dropped_count=3, reason="writer queue full", detected_utc=UTC),
    ]
    path = _recorded(tmp_path, samples=samples, extras=extras)
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        read_samples = catalog.samples(segment_id, limit=100)
        assert [row.node_id for row in read_samples] == [row.node_id for row in samples]
        assert [row.sequence for row in read_samples] == [row.sequence for row in samples]
        first = read_samples[0]
        assert first.status == "Good"
        assert first.value_text == "1.5"
        assert json.loads(first.value_json or "") == "1.5"
        assert first.variant_type == "Double"
        assert first.source_timestamp == UTC
        assert first.server_timestamp == UTC
        assert first.received_utc == UTC
        assert first.truncated is False
        assert first.stream_id is not None and first.batch_id is not None

        events = catalog.events(segment_id)
        assert len(events) == 1
        event = events[0]
        assert event.event_type == "AlarmType"
        assert event.severity == 700
        assert event.message == "high limit"
        assert json.loads(event.fields_json) == {"Severity": 700}
        assert event.condition_node_id == "ns=2;s=Cond"

        connections = catalog.connections(segment_id)
        assert len(connections) == 1
        assert connections[0].state == "connected"
        assert connections[0].previous_state == "disconnected"
        assert connections[0].detail == "ok"

        audits = catalog.audits(segment_id)
        assert len(audits) == 1
        assert audits[0].kind == "functional-tests"
        assert audits[0].outcome == "passed"
        assert audits[0].target == "ns=2;s=Tag"

        gaps = catalog.gaps(segment_id)
        assert len(gaps) == 1
        assert gaps[0].kind == "backpressure"
        assert gaps[0].dropped_count == 3
        assert gaps[0].reason == "writer queue full"


def test_meta_and_segment_identity_survive_the_round_trip(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(0)])
    with open_recording(path) as catalog:
        meta = catalog.meta()
        assert meta["format"] == "opcua-workbench-recording"
        assert meta["version"] == "1"
        segment = catalog.segments()[0]
        assert segment.name == "shift-A"
        assert segment.endpoint_url == "opc.tcp://x:4840"
        assert segment.session_name == "S1"
        assert segment.state == "closed"
        assert segment.stopped_utc
        assert catalog.segment(segment.id) == segment
        assert catalog.segment(999) is None


def test_streams_and_batches_report_what_the_writer_recorded(tmp_path: Path) -> None:
    samples = [_sample(i, node_id=f"ns=2;s=Tag{i % 2}") for i in range(12)]
    path = _recorded(tmp_path, samples=samples)
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        streams = catalog.streams(segment_id)
        assert sorted(stream.node_id for stream in streams) == ["ns=2;s=Tag0", "ns=2;s=Tag1"]
        assert sum(stream.sample_count for stream in streams) == 12
        batches = catalog.batches(segment_id)
        assert batches, "committed rows must have witnesses"
        for batch in batches:
            declared = json.loads(batch.counts_json)
            assert batch.rows == sum(declared.values())


# -- the document gate -----------------------------------------------------------
def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RecordingFormatError, match="does not exist"):
        open_recording(tmp_path / "absent.db")


def test_a_non_database_file_is_refused(tmp_path: Path) -> None:
    junk = tmp_path / "junk.db"
    junk.write_text("this is not a database", encoding="utf-8")
    with pytest.raises(RecordingFormatError):
        open_recording(junk)


def test_a_foreign_document_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "foreign.db"
    connection = sqlite3.connect(str(path))
    connection.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.execute("INSERT INTO meta (key, value) VALUES ('format', 'some-other-tool')")
    connection.commit()
    connection.close()
    with pytest.raises(RecordingFormatError, match="not an OPC UA Workbench recording"):
        open_recording(path)


def test_a_newer_version_is_refused_as_written_by_a_newer_build(tmp_path: Path) -> None:
    path = tmp_path / "newer.db"
    connection = sqlite3.connect(str(path))
    connection.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [("format", "opcua-workbench-recording"), ("version", "99")],
    )
    connection.commit()
    connection.close()
    with pytest.raises(RecordingFormatError, match="newer build"):
        open_recording(path)


def test_a_header_without_a_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "noversion.db"
    connection = sqlite3.connect(str(path))
    connection.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.execute("INSERT INTO meta (key, value) VALUES ('format', 'opcua-workbench-recording')")
    connection.commit()
    connection.close()
    with pytest.raises(RecordingFormatError, match="schema version"):
        open_recording(path)


# -- bounded reads -----------------------------------------------------------------
def test_limit_is_clamped_to_the_query_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _recorded(tmp_path, samples=[_sample(i) for i in range(40)])
    monkeypatch.setattr(query_module, "MAX_RECORDING_QUERY_ROWS", 25)
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        assert len(catalog.samples(segment_id, limit=MAX_RECORDING_QUERY_ROWS + 10_000)) == 25
        assert catalog.count_samples(segment_id) == 40  # counting is not capped


def test_offset_pages_without_repeats_or_gaps(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(i) for i in range(25)])
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        pages = [
            catalog.samples(segment_id, limit=10, offset=offset) for offset in (0, 10, 20)
        ]
        assert [len(page) for page in pages] == [10, 10, 5]
        sequences = [row.sequence for page in pages for row in page]
        assert sequences == list(range(25))


def test_since_and_until_filter_on_the_receive_time(tmp_path: Path) -> None:
    early = "2026-01-01T00:00:00.000Z"
    middle = "2026-01-01T00:00:01.000Z"
    late = "2026-01-01T00:00:02.000Z"
    path = _recorded(
        tmp_path,
        samples=[
            _sample(0, received=early),
            _sample(1, received=middle),
            _sample(2, received=late),
        ],
    )
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        window = catalog.samples(segment_id, since=middle, until=middle)
        assert [row.sequence for row in window] == [1]
        assert [row.sequence for row in catalog.samples(segment_id, since=middle)] == [1, 2]
        assert [row.sequence for row in catalog.samples(segment_id, until=middle)] == [0, 1]
        # A datetime is accepted too, normalised to the stored format.
        assert [row.sequence for row in catalog.samples(segment_id, since=BASE + timedelta(seconds=1))] == [1, 2]


def test_node_ids_selects_only_the_wanted_streams(tmp_path: Path) -> None:
    path = _recorded(
        tmp_path,
        samples=[_sample(i, node_id=f"ns=2;s=Tag{i % 3}") for i in range(9)],
    )
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        wanted = catalog.samples(segment_id, node_ids=("ns=2;s=Tag1",), limit=100)
        assert [row.node_id for row in wanted] == ["ns=2;s=Tag1"] * 3
        two = catalog.samples(segment_id, node_ids=("ns=2;s=Tag0", "ns=2;s=Tag2"), limit=100)
        assert {row.node_id for row in two} == {"ns=2;s=Tag0", "ns=2;s=Tag2"}
        assert catalog.count_samples(segment_id, node_ids=("ns=2;s=Tag1",)) == 3


def test_count_helpers_match_the_row_reads(tmp_path: Path) -> None:
    path = _recorded(
        tmp_path,
        samples=[_sample(i) for i in range(7)],
        extras=[GapRow(segment_id=0, kind="overflow", dropped_count=1, reason="x", detected_utc=UTC)],
    )
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        assert catalog.count_samples(segment_id) == len(catalog.samples(segment_id)) == 7
        assert catalog.count_events(segment_id) == len(catalog.events(segment_id)) == 0
        assert catalog.count_gaps(segment_id) == len(catalog.gaps(segment_id)) == 1


# -- trends (the one path, reused) ----------------------------------------------------
def test_trend_plots_stored_numbers_and_counts_what_it_skips(tmp_path: Path) -> None:
    numeric = [_sample(i, node_id="ns=2;s=Num", value=str(float(i))) for i in range(5)]
    text = [_sample(i, node_id="ns=2;s=Txt", value="not-a-number") for i in range(2)]
    path = _recorded(tmp_path, samples=[*numeric, *text])
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        series = catalog.trend(segment_id, "ns=2;s=Num")
        assert [point.value for point in series.points] == [0.0, 1.0, 2.0, 3.0, 4.0]
        assert series.time_based is True  # every stored row carries a source timestamp
        assert series.skipped == 0
        skipped = catalog.trend(segment_id, "ns=2;s=Txt")
        assert skipped.points == []
        assert skipped.skipped == 2


def test_trend_falls_back_to_row_order_when_a_timestamp_is_missing(tmp_path: Path) -> None:
    rows = [
        _sample(0, node_id="ns=2;s=Num", value="1.0"),
        ValueSampleRow(
            segment_id=0,
            sequence=1,
            node_id="ns=2;s=Num",
            status="Good",
            value_text="2.0",
            value_json="2.0",
            received_utc=UTC,
        ),  # no source/server timestamp
    ]
    path = _recorded(tmp_path, samples=rows)
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        series = catalog.trend(segment_id, "ns=2;s=Num")
        assert [point.value for point in series.points] == [1.0, 2.0]
        assert series.time_based is False  # the x axis falls back to row order


# -- reading never writes ---------------------------------------------------------------
def test_reading_a_recording_never_writes(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(i) for i in range(5)])
    before = os.stat(path)
    with open_recording(path) as catalog:
        segment_id = _segment_id(catalog)
        catalog.samples(segment_id, limit=100)
        catalog.events(segment_id)
        catalog.gaps(segment_id)
        catalog.trend(segment_id, "ns=2;s=Tag")
        catalog.meta()
    after = os.stat(path)
    assert before.st_mtime_ns == after.st_mtime_ns
    assert before.st_size == after.st_size
    assert not os.path.exists(path + "-wal") or os.path.getsize(path + "-wal") == 0


def test_the_reader_connection_is_query_only(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(0)])
    with open_recording(path) as catalog, pytest.raises(sqlite3.OperationalError):
        catalog._connection.execute("INSERT INTO meta (key, value) VALUES ('x', 'y')")


def test_a_closed_catalog_refuses_further_reads(tmp_path: Path) -> None:
    path = _recorded(tmp_path, samples=[_sample(0)])
    catalog = open_recording(path)
    catalog.close()
    with pytest.raises(RecordingError, match="is closed"):
        catalog.meta()
