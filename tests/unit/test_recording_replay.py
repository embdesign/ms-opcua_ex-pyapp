"""The pull-based replay clock: deterministic, bounded, read-only.

These tests drive :class:`ReplayController` with explicit ``advance`` calls —
they own the clock, so replay is fully deterministic and needs no thread, no
timer and no server. They pin:

* the timeline merges value samples and events into one time-ordered sequence;
* ``advance`` emits exactly the rows whose virtual time has passed, and a
  paused controller emits nothing;
* ``speed`` scales virtual time; ``seek`` moves without emitting; ``step``
  emits one row and pauses; ``reset`` rewinds;
* ``finished`` is honest — false on an empty timeline, true only past the last
  row, never because a read came back empty;
* the node filter and the bounded row count are honoured, and a truncated
  replay names itself;
* replaying a segment that does not exist is refused by name.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from opcua_workbench.defaults import MAX_RECORDING_QUERY_ROWS
from opcua_workbench.errors import RecordingError
from opcua_workbench.recording import (
    EventRow,
    RecordingStore,
    ReplayController,
    ValueSampleRow,
    open_recording,
)

BASE = datetime(2026, 1, 1, tzinfo=UTC)


def _at(ms: int) -> str:
    """An ISO-8601 ``Z`` timestamp ``ms`` milliseconds after the base epoch."""
    return (BASE + timedelta(milliseconds=ms)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _sample(sequence: int, node_id: str, ms: int) -> ValueSampleRow:
    return ValueSampleRow(
        segment_id=0,
        sequence=sequence,
        node_id=node_id,
        status="Good",
        value_text=str(sequence),
        value_json=json.dumps(sequence),
        received_utc=_at(ms),
        variant_type="Double",
    )


def _event(sequence: int, ms: int) -> EventRow:
    return EventRow(
        segment_id=0,
        sequence=sequence,
        received_utc=_at(ms),
        event_type="AlarmType",
        message=f"event {sequence}",
    )


def _recorded(tmp_path: Path, rows: list[object]) -> str:
    path = str(tmp_path / "recording.db")
    store = RecordingStore(path, session_name="S1", batch_size=10)
    store.start(name="shift-A")
    for row in rows:
        assert store.submit(row) is True  # type: ignore[arg-type]
    store.close()
    return path


def _controller(tmp_path: Path, rows: list[object], **kwargs: object) -> ReplayController:
    path = _recorded(tmp_path, rows)
    catalog = open_recording(path)
    segment_id = catalog.segments()[0].id
    return ReplayController(catalog, segment_id, **kwargs)  # type: ignore[arg-type]


# -- the timeline ----------------------------------------------------------------
def test_the_timeline_merges_values_and_events_in_time_order(tmp_path: Path) -> None:
    rows: list[object] = [
        _sample(0, "ns=2;s=A", 0),
        _sample(1, "ns=2;s=A", 100),
        _sample(2, "ns=2;s=A", 200),
        _event(0, 50),
        _event(1, 150),
    ]
    controller = _controller(tmp_path, rows)
    timeline = controller.timeline()
    assert [item.kind for item in timeline] == ["value", "event", "value", "event", "value"]
    assert [item.time_ms for item in timeline] == [0, 50, 100, 150, 200]
    assert [item.index for item in timeline] == [0, 1, 2, 3, 4]


def test_the_node_filter_limits_the_timeline(tmp_path: Path) -> None:
    rows: list[object] = [
        _sample(0, "ns=2;s=A", 0),
        _sample(1, "ns=2;s=B", 10),
        _sample(2, "ns=2;s=A", 20),
    ]
    controller = _controller(tmp_path, rows, node_ids=("ns=2;s=A",))
    assert [item.row.node_id for item in controller.timeline()] == ["ns=2;s=A", "ns=2;s=A"]


# -- the pull-based clock --------------------------------------------------------
def test_advance_emits_only_the_rows_whose_time_has_passed(tmp_path: Path) -> None:
    rows: list[object] = [_sample(i, "ns=2;s=A", i * 100) for i in range(3)]
    controller = _controller(tmp_path, rows)
    controller.play()
    assert [item.time_ms for item in controller.advance(0)] == [0]
    assert controller.advance(49) == []  # virtual time 49: the row at 100 is not due
    assert [item.time_ms for item in controller.advance(51)] == [100]  # virtual 100
    assert [item.time_ms for item in controller.advance(100)] == [200]  # virtual 200
    assert controller.finished()


def test_a_paused_controller_emits_nothing(tmp_path: Path) -> None:
    rows: list[object] = [_sample(i, "ns=2;s=A", i * 100) for i in range(3)]
    controller = _controller(tmp_path, rows)
    assert controller.advance(10_000) == []  # never played
    controller.play()
    controller.pause()
    assert controller.advance(10_000) == []


def test_speed_scales_virtual_time(tmp_path: Path) -> None:
    rows: list[object] = [_sample(i, "ns=2;s=A", i * 100) for i in range(5)]
    controller = _controller(tmp_path, rows)
    controller.play()
    controller.set_speed(2.0)
    emitted = controller.advance(200)  # 200 ms real → 400 ms virtual → rows 0..4
    assert [item.time_ms for item in emitted] == [0, 100, 200, 300, 400]
    assert controller.finished()


def test_speed_is_clamped_to_the_documented_bounds(tmp_path: Path) -> None:
    controller = _controller(tmp_path, [_sample(0, "ns=2;s=A", 0)])
    controller.set_speed(1_000_000)
    assert controller.speed == 50.0
    controller.set_speed(0.0)
    assert controller.speed == 0.1


# -- the discrete controls -------------------------------------------------------
def test_seek_moves_the_cursor_without_emitting(tmp_path: Path) -> None:
    rows: list[object] = [_sample(i, "ns=2;s=A", i * 100) for i in range(5)]
    controller = _controller(tmp_path, rows)
    controller.seek(200)
    status = controller.status()
    assert status.cursor_ms == 200
    assert status.emitted == 2  # rows at 0 and 100 are behind the cursor
    controller.play()
    assert [item.time_ms for item in controller.advance(0)] == [200]


def test_step_emits_one_row_and_pauses(tmp_path: Path) -> None:
    rows: list[object] = [_sample(i, "ns=2;s=A", i * 100) for i in range(3)]
    controller = _controller(tmp_path, rows)
    controller.play()
    first = controller.step()
    assert first is not None and first.time_ms == 0
    assert not controller.status().playing  # stepping pauses playback
    second = controller.step()
    assert second is not None and second.time_ms == 100
    assert controller.advance(10_000) == []  # still paused


def test_reset_rewinds_and_pauses(tmp_path: Path) -> None:
    rows: list[object] = [_sample(i, "ns=2;s=A", i * 100) for i in range(3)]
    controller = _controller(tmp_path, rows)
    controller.play()
    controller.advance(300)
    controller.reset()
    status = controller.status()
    assert not status.playing
    assert status.cursor_ms == 0
    assert status.emitted == 0


# -- honesty ---------------------------------------------------------------------
def test_finished_is_false_on_an_empty_timeline(tmp_path: Path) -> None:
    controller = _controller(tmp_path, [])
    assert not controller.finished()
    controller.play()
    assert controller.advance(10_000) == []
    assert not controller.finished()  # an empty read is never "finished"


def test_finished_is_true_only_past_the_last_row(tmp_path: Path) -> None:
    rows: list[object] = [_sample(i, "ns=2;s=A", i * 100) for i in range(2)]
    controller = _controller(tmp_path, rows)
    controller.play()
    controller.advance(0)
    assert not controller.finished()
    controller.advance(100)
    assert controller.finished()


def test_a_truncated_replay_names_itself(tmp_path: Path) -> None:
    rows: list[object] = [_sample(i, "ns=2;s=A", i) for i in range(5)]
    controller = _controller(tmp_path, rows, limit=2)
    status = controller.status()
    assert status.total == 2
    assert status.truncated
    assert "bounded" in status.summary_text()


def test_the_replay_is_bounded_by_the_documented_row_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A limit above the cap is clamped before it reaches the reader, never honoured literally.
    path = _recorded(tmp_path, [_sample(0, "ns=2;s=A", 0)])
    catalog = open_recording(path)
    seen: list[int] = []
    original_samples = catalog.samples

    def spy_samples(*args: object, limit: int = 0, **kwargs: object) -> list[ValueSampleRow]:
        seen.append(int(limit))
        return original_samples(*args, limit=limit, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(catalog, "samples", spy_samples)
    segment_id = catalog.segments()[0].id
    ReplayController(catalog, segment_id, limit=MAX_RECORDING_QUERY_ROWS + 10_000)
    assert seen and all(limit == MAX_RECORDING_QUERY_ROWS for limit in seen)


def test_replaying_an_unknown_segment_is_refused(tmp_path: Path) -> None:
    path = _recorded(tmp_path, [_sample(0, "ns=2;s=A", 0)])
    with open_recording(path) as catalog, pytest.raises(RecordingError, match="does not exist"):
        ReplayController(catalog, 999)


def test_close_clears_the_timeline(tmp_path: Path) -> None:
    rows: list[object] = [_sample(i, "ns=2;s=A", i * 100) for i in range(3)]
    controller = _controller(tmp_path, rows)
    controller.close()
    assert controller.timeline() == []
    assert controller.status().total == 0
