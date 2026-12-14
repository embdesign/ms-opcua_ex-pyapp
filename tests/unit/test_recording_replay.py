"""Replay: a pull-based, clock-free view of stored rows (never a client)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from opcua_workbench.recording import ReplayController, ValueRow

_MS = 1_000_000


def _rows() -> list[ValueRow]:
    return [
        ValueRow("s1", "ns=2;s=A", "10", received_ns=100 * _MS),
        ValueRow("s1", "ns=2;s=B", "20", received_ns=150 * _MS),
        ValueRow("s2", "ns=2;s=A", "30", received_ns=400 * _MS),
    ]


def test_offsets_are_relative_to_the_first_stored_row() -> None:
    controller = ReplayController(_rows())
    assert [row.offset_ns for row in controller.rows] == [0, 50 * _MS, 300 * _MS]
    assert controller.span_ns == 300 * _MS
    assert controller.row_count == 3
    assert controller.sessions == ("s1", "s2")
    assert controller.nodes == ("ns=2;s=A", "ns=2;s=B")
    assert controller.truncated is False


def test_rows_are_ordered_by_receive_time_even_when_offered_unsorted() -> None:
    controller = ReplayController(list(reversed(_rows())))
    assert [row.value_text for row in controller.rows] == ["10", "20", "30"]


def test_a_paused_replay_returns_nothing_and_does_not_move() -> None:
    controller = ReplayController(_rows())
    assert controller.playing is False
    assert controller.take(10_000 * _MS) == []
    assert controller.position_ns == 0


def test_playing_delivers_rows_only_when_they_are_due() -> None:
    controller = ReplayController(_rows())
    controller.play()
    first = controller.take(0)
    assert [row.value_text for row in first] == ["10"]
    assert controller.take(40 * _MS) == []
    second = controller.take(10 * _MS)
    assert [row.value_text for row in second] == ["20"]
    rest = controller.take(300 * _MS)
    assert [row.value_text for row in rest] == ["30"]
    assert controller.finished is True
    assert controller.state().progress == 1.0
    # A committed replay stays finished; it never invents rows or wraps around.
    assert controller.take(1_000 * _MS) == []
    assert len(controller.rows) == 3


def test_speed_multiplies_the_advance_and_is_bounded() -> None:
    controller = ReplayController(_rows(), speed=2.0)
    controller.play()
    controller.take(0)
    assert [row.value_text for row in controller.take(25 * _MS)] == ["20"]
    assert controller.position_ns == 50 * _MS

    for refused in (0, -1.0, 1e6):
        with pytest.raises(ValueError) as excinfo:
            controller.speed = refused
        assert "Replay speed" in str(excinfo.value)
    assert controller.speed == 2.0


def test_seek_moves_the_position_and_replays_rows_after_a_backward_jump() -> None:
    controller = ReplayController(_rows())
    controller.play()
    controller.take(0)
    assert [row.value_text for row in controller.take(400 * _MS)] == ["20", "30"]
    assert controller.finished is True

    assert controller.seek(50 * _MS) == 50 * _MS
    assert controller.finished is False
    assert [row.value_text for row in controller.take(0)] == ["20"]
    # Seeking to the end consumes everything; it never re-delivers the last row.
    assert controller.seek(300 * _MS) == controller.span_ns
    assert controller.finished is True

    # Clamped, never negative and never past the recorded span.
    assert controller.seek(-5) == 0
    assert controller.seek(10**12) == controller.span_ns
    assert controller.finished is True


def test_reset_returns_to_the_start_paused_and_keeps_the_speed() -> None:
    controller = ReplayController(_rows(), speed=5.0, playing=True)
    controller.take(1_000 * _MS)
    controller.reset()
    assert controller.position_ns == 0
    assert controller.playing is False
    assert controller.speed == 5.0
    assert controller.take(1_000 * _MS) == []


def test_negative_advance_is_refused() -> None:
    controller = ReplayController(_rows(), playing=True)
    with pytest.raises(ValueError) as excinfo:
        controller.take(-1)
    assert "non-negative" in str(excinfo.value)


def test_a_replay_of_nothing_is_finished_and_honest_about_it() -> None:
    controller = ReplayController([])
    assert controller.row_count == 0
    assert controller.span_ns == 0
    assert controller.finished is True
    assert controller.take(0) == []
    assert controller.state().progress == 1.0


def test_the_row_bound_truncates_and_says_so() -> None:
    controller = ReplayController(_rows(), max_rows=2)
    assert controller.row_count == 2
    assert controller.truncated is True
    assert controller.span_ns == 50 * _MS


def test_replay_never_imports_a_client_or_a_gui() -> None:
    code = (
        "import sys\n"
        "import opcua_workbench.recording.replay\n"
        "banned = [m for m in ('asyncua', 'PySide6') if m in sys.modules]\n"
        "raise SystemExit(1 if banned else 0)\n"
    )
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
