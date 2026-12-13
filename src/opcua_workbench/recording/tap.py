"""Turn live observations into recording rows.

The tap is the only place that converts a domain object into a stored row, and it
runs on the thread that observed the notification: the conversion is cheap, and
``RecordingStore.offer`` never blocks. Values are stringified before they reach the
store, so a GUI truncation can never reach the file.

Nothing here contacts a server; a recording is a document.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from ..models import EventRecord, MonitorSample
from .records import AuditRow, EventRow, TransitionRow, ValueRow
from .store import RecordingStore, StoreStats


def ns_from_datetime(value: datetime | None) -> int | None:
    """Nanoseconds since the epoch; a missing timestamp stays missing."""
    if value is None:
        return None
    moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return int(moment.timestamp() * 1_000_000_000)


class RecordingTap:
    """The bridge from domain objects to rows of one session's recording."""

    def __init__(self, store: RecordingStore, session: str) -> None:
        self._store = store
        self._session = session

    @property
    def session(self) -> str:
        return self._session

    def note_value(self, sample: MonitorSample) -> bool:
        """Record one monitored value (text, status and both timestamps)."""
        return self._store.offer(
            ValueRow(
                session=self._session,
                node_id=sample.node_id,
                value_text=sample.value_text,
                received_ns=ns_from_datetime(sample.received_at) or 0,
                status=sample.status,
                source_ns=ns_from_datetime(sample.source_timestamp),
                server_ns=ns_from_datetime(sample.server_timestamp),
            )
        )

    def note_event(self, record: EventRecord) -> bool:
        """Record one event with every field the server filled in."""
        return self._store.offer(
            EventRow(
                session=self._session,
                event_type=record.event_type,
                source_name=record.source_name,
                source_node=record.source_node,
                message=record.message,
                received_ns=ns_from_datetime(record.received_at) or 0,
                severity=record.severity,
                event_ns=ns_from_datetime(record.event_time),
                fields=record.fields,
            )
        )

    def note_transition(self, state: str, endpoint: str, at: datetime | None = None) -> bool:
        """Record a connection-state change (never a credential)."""
        return self._store.offer(
            TransitionRow(
                session=self._session,
                state=state,
                endpoint=endpoint,
                at_ns=ns_from_datetime(at or datetime.now(UTC)) or 0,
            )
        )

    def note_audit(
        self,
        operation: str,
        outcome: str,
        detail: str = "",
        at: datetime | None = None,
    ) -> bool:
        """Record what an operator action did — and what it did not do."""
        return self._store.offer(
            AuditRow(
                session=self._session,
                operation=operation,
                outcome=outcome,
                detail=detail,
                at_ns=ns_from_datetime(at or datetime.now(UTC)) or 0,
            )
        )

    def stats(self) -> StoreStats:
        return self._store.stats()


class RecordingSession:
    """One recording of one session: a storage core plus the tap that feeds it."""

    def __init__(
        self,
        path: Path | str,
        session: str,
        *,
        batch_size: int | None = None,
        max_pending: int | None = None,
    ) -> None:
        options: dict[str, int] = {}
        if batch_size is not None:
            options["batch_size"] = batch_size
        if max_pending is not None:
            options["max_pending"] = max_pending
        self._store = RecordingStore(path, **options)
        self.tap = RecordingTap(self._store, session)

    @property
    def path(self) -> Path:
        return self._store.path

    @property
    def active(self) -> bool:
        return self._store.running

    def start(self) -> RecordingSession:
        self._store.start()
        self.tap.note_transition("recording", str(self.path))
        return self

    def stop(self) -> StoreStats:
        self.tap.note_transition("recording-stopped", str(self.path))
        self._store.close()
        return self._store.stats()

    def stats(self) -> StoreStats:
        return self._store.stats()

    def __enter__(self) -> RecordingSession:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.stop()


__all__ = ["RecordingSession", "RecordingTap", "ns_from_datetime"]
