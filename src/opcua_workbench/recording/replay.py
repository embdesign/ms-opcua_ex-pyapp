"""Replay a recording: pull-based, clock-free, and never a client.

A replay is a **view of rows that were already stored**. It never constructs an
asyncua client, never resolves an endpoint and never touches a network: the rows
arrive from :mod:`opcua_workbench.recording.query`, and this module only decides
which of them are due at a position on the recording's own timeline.

Time is passed in, never sampled. :meth:`ReplayController.take` advances by the
amount the caller reports (a GUI timer, a test), so a replay is deterministic and
can be driven as fast as the operator likes without a sleep anywhere. Speeds are
bounded and the row count is bounded, and both bounds are named rather than
silently applied.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass

from .. import defaults
from .records import ValueRow


@dataclass(frozen=True, slots=True)
class ReplayRow:
    """One stored value at its offset from the start of the replay."""

    session: str
    node_id: str
    value_text: str
    received_ns: int
    offset_ns: int
    status: str = "Good"


@dataclass(frozen=True, slots=True)
class ReplayState:
    """A snapshot of the controller, for a status line (never a second clock)."""

    position_ns: int
    span_ns: int
    playing: bool
    speed: float
    offset_rows: int
    row_count: int
    truncated: bool

    @property
    def finished(self) -> bool:
        return self.offset_rows >= self.row_count

    @property
    def progress(self) -> float:
        """Fraction of the timeline consumed; ``0.0`` for an empty replay."""
        if self.span_ns <= 0:
            return 1.0 if self.finished else 0.0
        return min(1.0, self.position_ns / self.span_ns)


def _ordered(rows: Iterable[ValueRow]) -> tuple[ReplayRow, ...]:
    """Rows in recording-receive order, with offsets from the first row."""
    stored = sorted(rows, key=lambda row: row.received_ns)
    if not stored:
        return ()
    start = stored[0].received_ns
    return tuple(
        ReplayRow(
            session=row.session,
            node_id=row.node_id,
            value_text=row.value_text,
            received_ns=row.received_ns,
            offset_ns=row.received_ns - start,
            status=row.status,
        )
        for row in stored
    )


class ReplayController:
    """Pause, seek and speed over stored value rows (no sleeping, no client)."""

    def __init__(
        self,
        rows: Iterable[ValueRow],
        *,
        speed: float = 1.0,
        max_rows: int = defaults.RECORDING_MAX_REPLAY_ROWS,
        playing: bool = False,
        truncated: bool = False,
    ) -> None:
        bound = max(1, int(max_rows))
        ordered = _ordered(rows)
        # ``truncated`` carries a bound the loader already applied (it read one row
        # more than it handed over), so the replay states it without re-reading.
        self._truncated = bool(truncated) or len(ordered) > bound
        self._rows = ordered[:bound]
        self._offsets = [row.offset_ns for row in self._rows]
        self._speed = 1.0
        self.speed = speed
        self._position_ns = 0
        self._index = 0
        self._playing = bool(playing)

    # -- what a replay holds ------------------------------------------------

    @property
    def rows(self) -> tuple[ReplayRow, ...]:
        return self._rows

    @property
    def row_count(self) -> int:
        return len(self._rows)

    @property
    def truncated(self) -> bool:
        """True when the caller offered more rows than the bound allowed."""
        return self._truncated

    @property
    def sessions(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(row.session for row in self._rows))

    @property
    def nodes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(row.node_id for row in self._rows))

    @property
    def span_ns(self) -> int:
        return self._offsets[-1] if self._offsets else 0

    # -- playback controls --------------------------------------------------

    @property
    def speed(self) -> float:
        return self._speed

    @speed.setter
    def speed(self, value: float) -> None:
        candidate = float(value)
        if not candidate > 0:
            raise ValueError(f"Replay speed must be above 0, not {candidate}.")
        if candidate > defaults.RECORDING_MAX_REPLAY_SPEED:
            raise ValueError(
                f"Replay speed must not exceed {defaults.RECORDING_MAX_REPLAY_SPEED:g}, "
                f"not {candidate:g}."
            )
        self._speed = candidate

    @property
    def playing(self) -> bool:
        return self._playing

    def play(self) -> None:
        self._playing = True

    def pause(self) -> None:
        self._playing = False

    @property
    def position_ns(self) -> int:
        return self._position_ns

    @property
    def finished(self) -> bool:
        return self._index >= len(self._rows)

    def state(self) -> ReplayState:
        return ReplayState(
            position_ns=self._position_ns,
            span_ns=self.span_ns,
            playing=self._playing,
            speed=self._speed,
            offset_rows=self._index,
            row_count=len(self._rows),
            truncated=self._truncated,
        )

    def reset(self) -> None:
        """Back to the start, paused, keeping the speed the operator chose."""
        self._position_ns = 0
        self._index = 0
        self._playing = False

    def seek(self, position_ns: int) -> int:
        """Move to an absolute position, clamped to the recorded span.

        The playhead is placed *before* the first row at or after the position, so
        seeking to a row's own time delivers that row when playback continues, and a
        backward seek replays what was already shown. Seeking to the end finishes the
        replay. The return value is the position actually reached.
        """
        target = max(0, min(int(position_ns), self.span_ns))
        self._position_ns = target
        if target >= self.span_ns:
            self._index = len(self._rows)
        else:
            self._index = bisect_left(self._offsets, target)
        return target

    def take(self, delta_ns: int) -> list[ReplayRow]:
        """Rows that became due after ``delta_ns`` of wall time at the current speed.

        Paused, it returns nothing and does not move. It never waits: the caller
        owns the timer.
        """
        if delta_ns < 0:
            raise ValueError(f"A replay advances by a non-negative amount, not {delta_ns}.")
        if not self._playing:
            return []
        self._position_ns = min(self.span_ns, self._position_ns + int(delta_ns * self._speed))
        due: list[ReplayRow] = []
        while self._index < len(self._rows) and self._offsets[self._index] <= self._position_ns:
            due.append(self._rows[self._index])
            self._index += 1
        return due


__all__ = ["ReplayController", "ReplayRow", "ReplayState"]
