"""Offline replay of a recording segment: a pull-based clock, no client, no device.

:class:`ReplayController` reads one segment's value samples and events through
the read-only :class:`~opcua_workbench.recording.query.RecordingCatalog`,
merges them into a single time-ordered timeline, and hands the GUI the rows as
a function of *virtual* time. It owns **no thread and no timer**: the GUI
advances it from a ``QTimer`` (``REPLAY_TICK_MS``) by calling
:meth:`ReplayController.advance` with the real milliseconds that elapsed since
the last tick. That keeps replay pure — no ``asyncio``, no Qt, no ``asyncua`` —
and makes it deterministic and testable: a test controls time exactly.

The contract the GUI relies on:

* replay is **read-only**: it reads stored rows and emits them; it never
  constructs a client, never connects and never sends (the layer-boundary test
  forbids ``Client(`` and any device import under ``recording/``, and an
  integration test proves it by disabling sockets);
* the timeline is **bounded** by ``MAX_RECORDING_QUERY_ROWS`` — a replay never
  materialises an unbounded table;
* ``play``/``pause``/``seek``/``set_speed``/``step`` are the only controls, and
  ``finished`` is honest: it is true only when the cursor has passed the last
  row, never because a read silently came back empty.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from ..defaults import (
    DEFAULT_RECORDING_QUERY_ROWS,
    DEFAULT_REPLAY_SPEED,
    MAX_RECORDING_QUERY_ROWS,
    MAX_REPLAY_SPEED,
    MIN_REPLAY_SPEED,
)
from ..errors import RecordingError
from .query import RecordingCatalog
from .records import EventRow, ValueSampleRow

#: The two kinds of row a replay emits.
ReplayKind = Literal["value", "event"]


@dataclass(frozen=True, slots=True)
class ReplayItem:
    """One stored row positioned on the replay timeline."""

    kind: ReplayKind
    row: ValueSampleRow | EventRow
    time_ms: int
    index: int


@dataclass(slots=True)
class ReplayStatus:
    """A point-in-time view of a replay, for the page's status line."""

    segment_id: int
    playing: bool
    cursor_ms: int
    total: int
    emitted: int
    speed: float
    truncated: bool

    def summary_text(self) -> str:
        state = "playing" if self.playing else "paused"
        text = (
            f"{state} at {self.cursor_ms} ms · {self.emitted}/{self.total} rows"
            f" · {self.speed:g}× speed"
        )
        if self.truncated:
            text = f"{text} · replay bounded to {MAX_RECORDING_QUERY_ROWS} rows"
        return text


def _epoch_ms(text: str | None) -> int | None:
    """Milliseconds since the epoch for a stored ISO-8601 ``Z`` timestamp."""
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp() * 1000)


class ReplayController:
    """A pull-based replay clock over one recording segment."""

    def __init__(
        self,
        catalog: RecordingCatalog,
        segment_id: int,
        *,
        node_ids: tuple[str, ...] = (),
        limit: int = DEFAULT_RECORDING_QUERY_ROWS,
    ) -> None:
        self._catalog = catalog
        self._segment_id = int(segment_id)
        if catalog.segment(self._segment_id) is None:
            raise RecordingError(f"Segment {self._segment_id} does not exist in {catalog.path}.")
        self._node_ids = tuple(str(node_id) for node_id in node_ids)
        self._speed = min(MAX_REPLAY_SPEED, max(MIN_REPLAY_SPEED, float(DEFAULT_REPLAY_SPEED)))
        self._playing = False
        self._cursor_ms = 0
        self._virtual_ms = 0
        self._emitted = 0
        self._timeline: list[ReplayItem] = []
        self._times: list[int] = []
        self._truncated = False
        self._load(limit)

    # -- timeline --------------------------------------------------------------
    def _load(self, limit: int) -> None:
        bounded = max(0, min(int(limit), MAX_RECORDING_QUERY_ROWS))
        samples = self._catalog.samples(self._segment_id, node_ids=self._node_ids, limit=bounded)
        events = self._catalog.events(self._segment_id, limit=bounded)
        self._truncated = (
            self._catalog.count_samples(self._segment_id, node_ids=self._node_ids) > len(samples)
            or self._catalog.count_events(self._segment_id) > len(events)
        )
        entries: list[tuple[int, int, ReplayKind, Any]] = []
        for sample in samples:
            entries.append((_epoch_ms(sample.received_utc) or 0, int(sample.sequence), "value", sample))
        for event in events:
            entries.append((_epoch_ms(event.received_utc) or 0, int(event.sequence), "event", event))
        entries.sort(key=lambda entry: (entry[0], entry[1]))
        # The clock is relative to the first row: a replay starts at 0 ms, so the
        # cursor, seek and advance all speak in elapsed milliseconds, not epoch.
        base = entries[0][0] if entries else 0
        self._timeline = [
            ReplayItem(kind=kind, row=row, time_ms=time_ms - base, index=index)
            for index, (time_ms, _sequence, kind, row) in enumerate(entries)
        ]
        self._times = [item.time_ms for item in self._timeline]

    def timeline(self) -> list[ReplayItem]:
        """The merged, time-ordered rows (a copy; the caller cannot mutate state)."""
        return list(self._timeline)

    # -- controls --------------------------------------------------------------
    def play(self) -> None:
        """Start or resume playback from the cursor. Idempotent."""
        if not self._timeline:
            return
        if not self._playing:
            # Resume: the virtual clock continues from where the cursor is.
            self._virtual_ms = self._cursor_ms
        self._playing = True

    def pause(self) -> None:
        """Freeze the virtual clock at the cursor. Idempotent."""
        self._playing = False

    def set_speed(self, speed: float) -> None:
        """Set the playback multiplier, clamped to the documented bounds."""
        self._speed = min(MAX_REPLAY_SPEED, max(MIN_REPLAY_SPEED, float(speed)))

    @property
    def speed(self) -> float:
        return self._speed

    def seek(self, time_ms: int) -> None:
        """Move the cursor to the first row at or after ``time_ms`` without emitting."""
        self._cursor_ms = max(0, int(time_ms))
        self._virtual_ms = self._cursor_ms
        self._emitted = bisect_left(self._times, self._cursor_ms)

    def step(self) -> ReplayItem | None:
        """Emit exactly the next row and move the cursor onto it. Pauses playback."""
        self._playing = False
        if self._emitted >= len(self._timeline):
            return None
        item = self._timeline[self._emitted]
        self._emitted += 1
        self._cursor_ms = item.time_ms
        self._virtual_ms = self._cursor_ms
        return item

    def reset(self) -> None:
        """Pause and rewind to the start without discarding the timeline."""
        self._playing = False
        self.seek(0)

    # -- the pull-based clock --------------------------------------------------
    def advance(self, elapsed_ms: float) -> list[ReplayItem]:
        """Emit the rows whose virtual time falls within ``elapsed_ms`` of playback.

        The GUI calls this from its tick with the real milliseconds since the
        last call; at ``speed`` those become ``elapsed_ms * speed`` virtual
        milliseconds. When paused nothing is emitted and the clock does not move.
        """
        if not self._playing or not self._timeline:
            return []
        self._virtual_ms = max(self._cursor_ms, self._virtual_ms + int(elapsed_ms * self._speed))
        target = bisect_left(self._times, self._virtual_ms + 1)
        emitted = self._timeline[self._emitted : target]
        if emitted:
            self._emitted = target
            self._cursor_ms = emitted[-1].time_ms
        elif self._emitted >= len(self._timeline):
            self._cursor_ms = self._virtual_ms
        return emitted

    # -- state -----------------------------------------------------------------
    def finished(self) -> bool:
        """True only once the cursor has passed the last row of a non-empty timeline."""
        return bool(self._timeline) and self._emitted >= len(self._timeline)

    def status(self) -> ReplayStatus:
        return ReplayStatus(
            segment_id=self._segment_id,
            playing=self._playing,
            cursor_ms=self._cursor_ms,
            total=len(self._timeline),
            emitted=self._emitted,
            speed=self._speed,
            truncated=self._truncated,
        )

    def close(self) -> None:
        """Release the controller. The catalog belongs to the caller."""
        self._playing = False
        self._timeline = []
        self._times = []


__all__ = ["ReplayController", "ReplayItem", "ReplayKind", "ReplayStatus"]
