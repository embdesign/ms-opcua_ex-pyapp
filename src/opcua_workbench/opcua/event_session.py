"""The only live event subscription in the application.

One user-started event subscription per session. A notification becomes a plain
:class:`EventRecord` on the asyncio thread and is handed to the caller; this
module never touches Qt and never retries.

Verified API (asyncua 2.1.0): ``Subscription.subscribe_events(sourcenode,
evtypes, evfilter, queuesize)`` is a coroutine that builds the filter from the
event type when none is given and returns one integer handle. The handler
receives an ``asyncua.common.events.Event`` whose attributes are named after the
selected browse paths (``Severity``, ``Message``, ``SourceName``, ...; a nested
field keeps its ``AckedState/Id`` path).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from asyncua import Client

from ..models import EventConfig, EventRecord
from . import node_reader

_logger = logging.getLogger(__name__)

EventCallback = Callable[[EventRecord], None]

#: Attributes asyncua puts on the event object itself; they are not fields.
_EVENT_INTERNALS = frozenset(
    {
        "server_handle",
        "select_clauses",
        "event_fields",
        "data_types",
        "emitting_node",
        "internal_properties",
    }
)


def _text(value: Any) -> str:
    """Text for one event field, without inventing a value the server omitted."""
    if value is None:
        return "not stated"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    return node_reader.format_value(value) or "not stated"


def _severity(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _field_pairs(event: Any) -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    for name, value in vars(event).items():
        if name in _EVENT_INTERNALS or name.startswith("_"):
            continue
        pairs.append((name, _text(value)))
    return tuple(pairs)


def record_from_event(event: Any) -> EventRecord:
    """Turn one asyncua event object into the domain record (no invention)."""
    event_time = getattr(event, "Time", None)
    return EventRecord(
        event_type=_text(getattr(event, "EventType", None)),
        source_name=_text(getattr(event, "SourceName", None)),
        source_node=_text(getattr(event, "SourceNode", None)),
        message=_text(getattr(event, "Message", None)),
        severity=_severity(getattr(event, "Severity", None)),
        event_time=event_time if isinstance(event_time, datetime) else None,
        fields=_field_pairs(event),
    )


class _EventSubscriptionHandler:
    """Adapts asyncua's handler protocol to ``EventCallback``."""

    def __init__(self, emit: EventCallback) -> None:
        self._emit = emit

    def datachange_notification(self, node: Any, val: Any, data: Any) -> None:  # noqa: ARG002
        """An event subscription receives no data changes; the protocol requires the method."""

    def status_change_notification(self, status: Any) -> None:
        _logger.warning("The event subscription reported a status change: %s", status.Status)

    def event_notification(self, event: Any) -> None:
        self._emit(record_from_event(event))


class LiveEvents:
    """One event subscription over one notifier node."""

    def __init__(self, emit: EventCallback) -> None:
        self._emit = emit
        self._subscription: Any = None
        self._handle: int | None = None
        self._source_node_id = ""

    @property
    def is_active(self) -> bool:
        return self._subscription is not None

    @property
    def source_node_id(self) -> str:
        return self._source_node_id

    async def start(
        self, client: Client, source_node_id: str, config: EventConfig
    ) -> str:
        """Subscribe to events of ``source_node_id``; returns the node it watches."""
        if self._subscription is not None:
            raise RuntimeError("An event subscription is already running; stop it first.")
        settings = config.normalised()
        source = client.get_node(node_reader.parse_node_id(source_node_id))
        subscription = await client.create_subscription(
            settings.publishing_interval_ms, _EventSubscriptionHandler(self._emit)
        )
        try:
            handle = await subscription.subscribe_events(source, queuesize=settings.queue_size)
        except Exception:
            await subscription.delete()
            raise
        self._subscription = subscription
        self._handle = handle
        self._source_node_id = source_node_id
        return source_node_id

    async def stop(self) -> None:
        subscription = self._subscription
        handle = self._handle
        self._subscription = None
        self._handle = None
        self._source_node_id = ""
        if subscription is None:
            return
        try:
            if handle is not None:
                await subscription.unsubscribe(handle)
        finally:
            await subscription.delete()


__all__ = ["EventCallback", "LiveEvents", "record_from_event"]
