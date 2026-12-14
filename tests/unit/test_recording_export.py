"""Streamed export: what a recording holds, with the coverage it declares."""

from __future__ import annotations

import csv
import inspect
import json

from opcua_workbench.recording import (
    COMMENT_PREFIX,
    CSV_COLUMNS,
    EXPORT_FORMAT,
    EXPORT_VERSION,
    GapRow,
    RecordingStore,
    ValueRow,
    export_csv,
    export_json,
)
from opcua_workbench.recording.query import iter_value_rows


def _record(path, rows: list[ValueRow]) -> None:
    store = RecordingStore(path)
    store.start()
    try:
        for row in rows:
            store.offer(row)
        assert store.flush(timeout=10.0)
    finally:
        store.close()


def _five(path) -> None:
    _record(
        path,
        [
            ValueRow("s1", "ns=2;s=A", "1", received_ns=100),
            ValueRow("s1", "ns=2;s=A", "2", received_ns=200, status="Bad"),
            ValueRow("s1", "ns=2;s=B", "3", received_ns=300, source_ns=250),
            ValueRow("s2", "ns=2;s=A", "4", received_ns=400),
            ValueRow("s2", "ns=2;s=A", "5", received_ns=500),
        ],
    )


def _csv_body(path) -> tuple[list[str], list[list[str]]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    comments = [line for line in lines if line.startswith(COMMENT_PREFIX)]
    body = [line for line in lines if not line.startswith(COMMENT_PREFIX)]
    return comments, list(csv.reader(body))


def test_a_json_export_carries_the_coverage_block_and_every_row(tmp_path) -> None:
    source = tmp_path / "rec.db"
    _five(source)
    target = tmp_path / "out" / "recording.json"
    result = export_json(source, target)

    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["format"] == EXPORT_FORMAT
    assert document["version"] == EXPORT_VERSION
    coverage = document["coverage"]
    assert coverage["source_format"] == "opcua-workbench-recording"
    assert coverage["source_version"] == 1
    assert coverage["sessions"] == ["s1", "s2"]
    assert coverage["value_rows"] == 5
    assert coverage["source_value_rows"] == 5
    assert coverage["first_ns"] == 100
    assert coverage["last_ns"] == 500
    assert coverage["span_ns"] == 400
    assert coverage["dropped_rows"] == 0
    assert coverage["truncated"] is False
    assert coverage["table_counts"]["value_samples"] == 5
    assert any("never omitted" in claim for claim in coverage["claims"])

    assert [row["value_text"] for row in document["rows"]] == ["1", "2", "3", "4", "5"]
    assert document["rows"][1]["status"] == "Bad"
    assert document["rows"][2]["source_ns"] == 250
    assert result.rows == 5
    assert result.coverage.value_rows == 5
    assert "5 value row(s)" in result.coverage.describe()
    assert "0.000 s" in result.coverage.describe()


def test_a_csv_export_prints_its_coverage_before_the_table(tmp_path) -> None:
    source = tmp_path / "rec.db"
    _five(source)
    target = tmp_path / "out" / "recording.csv"
    result = export_csv(source, target)

    comments, rows = _csv_body(target)
    assert comments
    assert any(line.startswith(f"{COMMENT_PREFIX} format: ") for line in comments)
    assert any("source: opcua-workbench-recording v1" in line for line in comments)
    assert any("exported value rows: 5" in line for line in comments)
    assert any("sessions: s1, s2" in line for line in comments)
    assert rows[0] == list(CSV_COLUMNS)
    assert [row[2] for row in rows[1:]] == ["1", "2", "3", "4", "5"]
    # A missing source timestamp stays empty rather than becoming zero.
    assert rows[1][4] == ""
    assert rows[3][4] == "250"
    assert result.rows == 5


def test_filters_and_the_bound_are_declared_not_hidden(tmp_path) -> None:
    source = tmp_path / "rec.db"
    _five(source)

    filtered = export_json(source, tmp_path / "s2.json", sessions=["s2"])
    document = json.loads(filtered.path.read_text(encoding="utf-8"))
    assert [row["value_text"] for row in document["rows"]] == ["4", "5"]
    assert document["coverage"]["sessions"] == ["s2"]
    assert document["coverage"]["source_value_rows"] == 2

    bounded = export_csv(source, tmp_path / "bounded.csv", limit=3)
    assert bounded.rows == 3
    assert bounded.coverage.truncated is True
    assert "bounded to the first 3" in bounded.coverage.describe()
    comments, rows = _csv_body(bounded.path)
    assert len(rows) == 4  # header + three rows
    assert any("bounded export: only the first 3 row(s)" in line for line in comments)


def test_a_gap_in_the_recording_is_named_in_the_export(tmp_path) -> None:
    source = tmp_path / "rec.db"
    _five(source)
    store = RecordingStore(source)
    store.start()
    try:
        store.offer_gap(GapRow(at_ns=350, dropped=7, reason="queue full (drop newest)"))
        assert store.flush(timeout=10.0)
    finally:
        store.close()

    result = export_json(source, tmp_path / "gap.json")
    document = json.loads(result.path.read_text(encoding="utf-8"))
    assert document["coverage"]["dropped_rows"] == 7
    assert document["coverage"]["gaps"][0]["dropped"] == 7
    assert "7 row(s) were dropped" in result.coverage.describe()

    # The CSV names the loss in its own coverage block before the table starts.
    csv_result = export_csv(source, tmp_path / "gap.csv")
    comments, _rows = _csv_body(csv_result.path)
    assert any("gap at 350: 7 row(s) dropped" in line for line in comments)
    assert any("the recording dropped are not in this file" in line for line in comments)


def test_an_empty_recording_exports_an_honest_empty_document(tmp_path) -> None:
    source = tmp_path / "empty.db"
    _record(source, [])
    result = export_json(source, tmp_path / "empty.json")
    document = json.loads(result.path.read_text(encoding="utf-8"))
    assert document["rows"] == []
    assert document["coverage"]["value_rows"] == 0
    assert document["coverage"]["first_ns"] is None
    assert result.rows == 0
    assert "0 value row(s)" in result.coverage.describe()


def test_a_large_recording_exports_through_a_streaming_reader(tmp_path) -> None:
    source = tmp_path / "big.db"
    _record(source, [ValueRow("s1", "ns=2;s=A", str(index), received_ns=index) for index in range(1200)])
    # The reader is a generator, so the export never holds the recording in memory.
    assert inspect.isgeneratorfunction(iter_value_rows)

    result = export_json(source, tmp_path / "big.json")
    document = json.loads(result.path.read_text(encoding="utf-8"))
    assert result.rows == 1200
    assert document["coverage"]["value_rows"] == 1200
    assert len(document["rows"]) == 1200
    assert document["rows"][0]["value_text"] == "0"
    assert document["rows"][-1]["value_text"] == "1199"
    assert document["coverage"]["span_ns"] == 1199
