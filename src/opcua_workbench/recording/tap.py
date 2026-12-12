"""The capture tap: the only place a live notification becomes a stored row.

``RecordingTap`` sits on the asyncio thread, in front of the runner's
``progress.emit`` marshalling, so what is recorded is the notification object
the protocol layer produced — before any GUI truncation, column cut or
details-pane reformatting. The monitor's un-truncated ``value``/``value_text``
pair and the event's **complete** ``fields`` dict are preserved here precisely
because this is the last point where they still exist in full.

The tap is pure: it maps model objects to row records and hands them to the
one writer (:class:`~opcua_workbench.recording.store.RecordingStore`). It
imports neither ``asyncua`` nor Qt nor ``asyncio``, and it never contacts a
device — a recording is written from notifications that were already delivered.

:meth:`RecordingTap.make_emitter` is the tee the monitor and events pages
install at their ``emit=`` call sites: the row is submitted inside its own
``try/except`` **before** the primary callback runs, so a recorder failure can
never starve the GUI and a GUI failure can never lose a row.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from ..errors import RecordingError
from ..models import (
    EventNotification,
    MonitorNotification,
    MonitorStatusEvent,
    iso_utc,
    utc_now,
)
from ..models.recording import AUDIT_KINDS, GapKind
from .records import AuditRow, ConnectionRow, EventRow, GapRow, ValueSampleRow
from .store import RecordingStore

_logger = logging.getLogger(__name__)

#: The subscription status that needs no evidence row.
_STATUS_GOOD = "Good"


class RecordingTap:
    """Maps emitted model objects to recording rows and submits them to the store.

    Every method is safe to call from the asyncio worker thread: ``submit()``
    never blocks and the tap never raises out of a notification path.
    """

    def __init__(self, store: RecordingStore, *, session_name: str = "") -> None:
        self._store = store
        self._session_name = session_name
        self._unknown_payloads = 0

    # -- introspection -----------------------------------------------------
    @property
    def store(self) -> RecordingStore:
        return self._store

    @property
    def session_name(self) -> str:
        return self._session_name

    @property
    def unknown_payloads(self) -> int:
        """How many payloads of an unrecognised type this tap was handed.

        An unknown payload is counted, never raised into the notification path:
        a new progress type must not break recording or the GUI.
        """
        return self._unknown_payloads

    # -- notification capture ----------------------------------------------
    def feed(self, payload: Any) -> bool:
        """Map one emitted payload to a row and submit it. Returns ``True`` when stored.

        ``MonitorNotification`` → ``value_sample`` (both the JSON-safe ``value``
        and the un-truncated ``value_text``, both timestamps);
        ``EventNotification`` → ``event_record`` with the complete ``fields``
        dict; a non-``Good`` ``MonitorStatusEvent`` → ``gap_record`` evidence
        (a subscription fact is a gap fact, never a connection fact). Anything
        else is counted and refused.
        """
        if isinstance(payload, MonitorNotification):
            return self._store.submit(self.sample_row(payload))
        if isinstance(payload, EventNotification):
            return self._store.submit(self.event_row(payload))
        if isinstance(payload, MonitorStatusEvent):
            if payload.status == _STATUS_GOOD:
                return False
            return self._store.submit(self._status_gap_row(payload))
        self._unknown_payloads += 1
        _logger.debug("Recording tap ignored an unknown payload of type %s", type(payload).__name__)
        return False

    def sample_row(self, notification: MonitorNotification) -> ValueSampleRow:
        """The storage form of one data-change notification, before GUI truncation."""
        return ValueSampleRow(
            segment_id=0,  # the writer stamps the real id inside the batch
            sequence=int(notification.sequence),
            node_id=notification.node_id,
            status=notification.status,
            value_text=notification.value_text,
            received_utc=iso_utc(notification.received_at) or "",
            variant_type=notification.variant_type or "",
            value_json=_dump_value(notification.value),
            source_timestamp=notification.source_timestamp,
            server_timestamp=notification.server_timestamp,
            truncated=bool(notification.truncated),
        )

    def event_row(self, notification: EventNotification) -> EventRow:
        """The storage form of one event, keeping every selected field."""
        return EventRow(
            segment_id=0,
            sequence=int(notification.sequence),
            received_utc=iso_utc(notification.received_at) or "",
            event_type=notification.event_type,
            event_type_id=notification.event_type_id,
            source_node=notification.source_node,
            source_name=notification.source_name,
            severity=notification.severity,
            message=notification.message,
            time_utc=notification.time,
            receive_time_utc=notification.receive_time,
            event_id=notification.event_id,
            condition_node_id=notification.condition_node_id,
            fields_json=json.dumps(dict(notification.fields), ensure_ascii=False, default=str),
        )

    def _status_gap_row(self, event: MonitorStatusEvent) -> GapRow:
        """A non-Good subscription status is persisted as gap evidence.

        ``dropped_count`` is 0: the server reported a condition, it did not
        prove a count of lost samples, and the tap must not invent one.
        """
        return GapRow(
            segment_id=0,
            kind=GapKind.OVERFLOW.value,
            dropped_count=0,
            reason=f"subscription status {event.status}" + (f": {event.detail}" if event.detail else ""),
            detected_utc=iso_utc(event.received_at) or "",
        )

    # -- session facts -------------------------------------------------------
    def note_connection(
        self, state: str, *, previous: str | None = None, detail: str = "", source: str = ""
    ) -> bool:
        """Record one connection-state transition observed for the session."""
        return self._store.submit(
            ConnectionRow(
                segment_id=0,
                state=state,
                observed_utc=iso_utc(utc_now()) or "",
                previous_state=previous,
                detail=detail,
                source=source,
            )
        )

    def note_audit(
        self,
        kind: str,
        operation: str,
        outcome: str,
        *,
        target: str = "",
        detail: str = "",
        authority: str = "",
    ) -> bool:
        """Record one operation-audit outcome.

        ``kind`` must come from the shared :data:`AUDIT_KINDS` vocabulary;
        inventing a kind is a programming error and is refused, while the
        outcome stays inside the shared ``STATUS_*`` result vocabulary that the
        audit column reuses.
        """
        if kind not in AUDIT_KINDS:
            raise RecordingError(
                f"Unknown audit kind {kind!r}; the recording vocabulary is {', '.join(AUDIT_KINDS)}."
            )
        return self._store.submit(
            AuditRow(
                segment_id=0,
                kind=kind,
                operation=operation,
                outcome=outcome,
                requested_utc=iso_utc(utc_now()) or "",
                target=target,
                detail=detail,
                authority=authority,
            )
        )

    # -- the tee -------------------------------------------------------------
    def make_emitter(self, primary: Callable[[Any], None] | None = None) -> Callable[[Any], None]:
        """Return one callback that records ``payload`` and then forwards it.

        The row is submitted inside its own ``try/except`` **before** the
        primary callback runs: a recorder failure is logged and counted and can
        never starve the GUI, and a raising GUI callback can never lose the row
        that was already queued.
        """

        def emit(payload: Any) -> None:
            try:
                self.feed(payload)
            except Exception as exc:  # noqa: BLE001 - a recorder must never break a stream
                _logger.warning("Recording could not store a notification: %s", exc)
            if primary is not None:
                primary(payload)

        return emit


def _dump_value(value: Any) -> str | None:
    """JSON-encode a notification value; a value that cannot be encoded is omitted."""
    if value is None:
        return None
    try:
        return json.dumps(value, default=str, ensure_ascii=False)
    except (TypeError, ValueError):  # pragma: no cover - default=str covers real payloads
        return None


__all__ = ["RecordingTap"]
