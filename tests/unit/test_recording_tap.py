"""Unit tests for the capture tap: the only place a notification becomes a row.

These run without Qt, without a server and without asyncio: the tap maps model
objects to row records and hands them to a real :class:`RecordingStore` opened
on a temp file, so what is asserted is exactly what would be committed.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from opcua_workbench.errors import RecordingError
from opcua_workbench.models import (
    STATUS_PASSED,
    EventNotification,
    MonitorNotification,
    MonitorStatusEvent,
)
from opcua_workbench.models.recording import AUDIT_KINDS, GapKind
from opcua_workbench.recording import RecordingStore, RecordingTap, open_recording

BASE = datetime(2026, 1, 1, tzinfo=UTC)


def _at(ms: int) -> datetime:
    return BASE + timedelta(milliseconds=ms)


def _store(tmp_path: Path, name: str = "tap") -> RecordingStore:
    store = RecordingStore(tmp_path / f"{name}.db")
    store.start(name=name)
    return store


def _notification(**overrides: Any) -> MonitorNotification:
    payload: dict[str, Any] = {
        "sequence": 7,
        "node_id": "ns=2;s=Temperature",
        "value": 21.5,
        "value_text": "21.5",
        "status": "Good",
        "variant_type": "Double",
        "source_timestamp": "2026-01-01T00:00:00.100Z",
        "server_timestamp": "2026-01-01T00:00:00.090Z",
        "received_at": _at(123),
        "truncated": False,
    }
    payload.update(overrides)
    return MonitorNotification(**payload)


def _event(**overrides: Any) -> EventNotification:
    payload: dict[str, Any] = {
        "sequence": 3,
        "event_type": "BaseEventType",
        "event_type_id": "i=2041",
        "source_node": "i=2253",
        "source_name": "Server",
        "severity": 500,
        "message": "Demo event",
        "time": "2026-01-01T00:00:00.000Z",
        "receive_time": "2026-01-01T00:00:00.050Z",
        "event_id": "AAEC",
        "condition_node_id": "",
        "fields": {"Message": "Demo event", "Severity": "500", "EventId": "AAEC"},
        "received_at": _at(45),
    }
    payload.update(overrides)
    return EventNotification(**payload)


# -- feed: value samples ------------------------------------------------------
def test_feed_stores_a_value_sample_with_every_field(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store, session_name="S1")
    assert tap.feed(_notification()) is True
    store.close()
    with open_recording(store.path) as catalog:
        rows = catalog.samples(store._segment_id or 0)
    assert len(rows) == 1
    row = rows[0]
    assert row.sequence == 7
    assert row.node_id == "ns=2;s=Temperature"
    assert row.status == "Good"
    assert row.variant_type == "Double"
    assert row.value_text == "21.5"
    assert json.loads(row.value_json or "") == 21.5
    assert row.source_timestamp == "2026-01-01T00:00:00.100Z"
    assert row.server_timestamp == "2026-01-01T00:00:00.090Z"
    assert row.received_utc == "2026-01-01T00:00:00.123Z"
    assert row.truncated is False


def test_feed_preserves_the_untruncated_value_and_truncated_flag(tmp_path: Path) -> None:
    """The GUI cuts value_text to 300 chars; the tap stores what it was given."""
    long_text = "x" * 4000
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.feed(_notification(value_text=long_text, truncated=True)) is True
    store.close()
    with open_recording(store.path) as catalog:
        row = catalog.samples(store._segment_id or 0)[0]
    assert row.value_text == long_text
    assert row.truncated is True


def test_feed_stores_a_non_json_value_as_text(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.feed(_notification(value=object(), value_text="object")) is True
    store.close()
    with open_recording(store.path) as catalog:
        row = catalog.samples(store._segment_id or 0)[0]
    assert row.value_text == "object"
    assert isinstance(json.loads(row.value_json or ""), str)


# -- feed: events ---------------------------------------------------------------
def test_feed_keeps_the_complete_fields_dict(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.feed(_event()) is True
    store.close()
    with open_recording(store.path) as catalog:
        row = catalog.events(store._segment_id or 0)[0]
    assert row.sequence == 3
    assert row.event_type == "BaseEventType"
    assert row.severity == 500
    assert row.message == "Demo event"
    assert json.loads(row.fields_json) == {"Message": "Demo event", "Severity": "500", "EventId": "AAEC"}


def test_feed_stores_a_condition_event_with_its_node(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.feed(_event(condition_node_id="ns=2;s=Cond1")) is True
    store.close()
    with open_recording(store.path) as catalog:
        row = catalog.events(store._segment_id or 0)[0]
    assert row.condition_node_id == "ns=2;s=Cond1"


# -- feed: subscription status --------------------------------------------------
def test_a_non_good_status_becomes_gap_evidence(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.feed(MonitorStatusEvent(status="Unclosed", detail="queue overflow", received_at=_at(9))) is True
    store.close()
    with open_recording(store.path) as catalog:
        gaps = catalog.gaps(store._segment_id or 0)
    assert len(gaps) == 1
    assert gaps[0].kind == GapKind.OVERFLOW.value
    assert "Unclosed" in gaps[0].reason
    assert "queue overflow" in gaps[0].reason
    assert gaps[0].dropped_count == 0  # the server reported a condition, not a count


def test_a_good_status_stores_nothing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.feed(MonitorStatusEvent(status="Good")) is False
    store.close()
    with open_recording(store.path) as catalog:
        assert catalog.gaps(store._segment_id or 0) == []


def test_an_unknown_payload_is_counted_not_raised(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.feed(object()) is False
    assert tap.feed("not a notification") is False
    assert tap.unknown_payloads == 2
    store.close()


# -- connection and audit -------------------------------------------------------
def test_note_connection_stores_a_transition(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.note_connection("connected", previous="disconnected", detail="opc.tcp://x", source="session")
    store.close()
    with open_recording(store.path) as catalog:
        rows = catalog.connections(store._segment_id or 0)
    assert len(rows) == 1
    assert rows[0].state == "connected"
    assert rows[0].previous_state == "disconnected"
    assert rows[0].detail == "opc.tcp://x"
    assert rows[0].source == "session"


def test_note_audit_stores_an_outcome(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.note_audit(
        "functional-tests", "functional-tests.run", STATUS_PASSED, detail="11 passed", authority="operator"
    )
    store.close()
    with open_recording(store.path) as catalog:
        rows = catalog.audits(store._segment_id or 0)
    assert len(rows) == 1
    assert rows[0].kind == "functional-tests"
    assert rows[0].outcome == STATUS_PASSED
    assert rows[0].authority == "operator"


@pytest.mark.parametrize("kind", AUDIT_KINDS)
def test_note_audit_accepts_the_shared_vocabulary(tmp_path: Path, kind: str) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    assert tap.note_audit(kind, "op", STATUS_PASSED) is True
    store.close()


def test_note_audit_refuses_an_invented_kind(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    with pytest.raises(RecordingError, match="Unknown audit kind"):
        tap.note_audit("device-lock", "op", STATUS_PASSED)
    store.close()


# -- the tee ---------------------------------------------------------------------
def test_the_emitter_records_then_forwards(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    seen: list[Any] = []
    emit = tap.make_emitter(seen.append)
    notification = _notification()
    emit(notification)
    assert seen == [notification]  # the GUI callback got the payload
    store.close()
    with open_recording(store.path) as catalog:
        assert len(catalog.samples(store._segment_id or 0)) == 1


def test_a_raising_store_never_blocks_the_gui(tmp_path: Path) -> None:
    store = _store(tmp_path)

    class Boom(RecordingStore):
        def submit(self, row: Any) -> bool:  # noqa: ANN401 - deliberate fault
            raise RuntimeError("disk on fire")

    boom = Boom(tmp_path / "boom.db")
    boom.start(name="boom")
    tap = RecordingTap(boom)
    seen: list[Any] = []
    emit = tap.make_emitter(seen.append)
    emit(_notification())  # must not raise
    assert len(seen) == 1  # the GUI still got its payload
    boom.close()
    store.close()


def test_a_raising_gui_callback_never_loses_the_row(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)

    def primary(_payload: Any) -> None:
        raise RuntimeError("widget died")

    emit = tap.make_emitter(primary)
    with pytest.raises(RuntimeError, match="widget died"):
        emit(_notification())
    store.close()
    with open_recording(store.path) as catalog:
        assert len(catalog.samples(store._segment_id or 0)) == 1


def test_the_emitter_without_a_primary_still_records(tmp_path: Path) -> None:
    store = _store(tmp_path)
    tap = RecordingTap(store)
    emit = tap.make_emitter()
    emit(_event())
    store.close()
    with open_recording(store.path) as catalog:
        assert len(catalog.events(store._segment_id or 0)) == 1
