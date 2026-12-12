"""The only live subscription in the application.

One user-started data-change subscription per session. Notifications are turned
into plain :class:`MonitorSample` objects on the asyncio thread and handed to the
caller; this module never touches Qt and never retries.

Verified API (asyncua 2.1.0): ``create_subscription``, ``subscribe_data_change``,
``unsubscribe`` and ``delete`` are coroutines; the handler receives
``(node, value, data)`` where ``data.monitored_item.Value`` is the DataValue.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

from asyncua import Client, ua

from ..models import MonitorConfig, MonitoredItem, MonitorSample
from . import node_reader
from .ua_names import status_name

_logger = logging.getLogger(__name__)

SampleCallback = Callable[[MonitorSample], None]


class _MonitorHandler:
    """Adapts asyncua's handler protocol to ``SampleCallback``."""

    def __init__(self, emit: SampleCallback) -> None:
        self._emit = emit

    def datachange_notification(self, node: Any, val: Any, data: Any) -> None:
        data_value = getattr(getattr(data, "monitored_item", None), "Value", None)
        status = "Good"
        source = None
        server = None
        if isinstance(data_value, ua.DataValue):
            status = status_name(data_value.StatusCode)
            source = data_value.SourceTimestamp or None
            server = data_value.ServerTimestamp or None
        self._emit(
            MonitorSample(
                node_id=node.nodeid.to_string(),
                value_text=node_reader.format_value(val),
                status=status,
                source_timestamp=source,
                server_timestamp=server,
            )
        )

    def status_change_notification(self, status: Any) -> None:
        _logger.warning("The subscription reported a status change: %s", status_name(status.Status))

    def event_notification(self, event: Any) -> None:  # noqa: ARG002 - protocol requires it
        """A data-change subscription receives no events; the protocol requires the method."""


class LiveMonitor:
    """One subscription over a set of nodes."""

    def __init__(self, emit: SampleCallback) -> None:
        self._emit = emit
        self._subscription: Any = None
        self._handles: list[int] = []
        self._items: list[MonitoredItem] = []

    @property
    def is_active(self) -> bool:
        return self._subscription is not None

    @property
    def items(self) -> list[MonitoredItem]:
        return list(self._items)

    async def start(
        self, client: Client, node_ids: Iterable[str], config: MonitorConfig
    ) -> list[MonitoredItem]:
        if self._subscription is not None:
            raise RuntimeError("A monitor is already running; stop it first.")
        settings = config.normalised()
        nodes = [client.get_node(node_reader.parse_node_id(node_id)) for node_id in node_ids]
        if not nodes:
            raise ValueError("A monitor needs at least one node.")
        subscription = await client.create_subscription(
            settings.publishing_interval_ms, _MonitorHandler(self._emit)
        )
        try:
            result = await subscription.subscribe_data_change(
                nodes,
                queuesize=settings.queue_size,
                sampling_interval=settings.sampling_interval_ms,
            )
        except Exception:
            await subscription.delete()
            raise
        self._subscription = subscription
        self._items = _items_from_result(nodes, result)
        self._handles = [item.server_handle for item in self._items if item.server_handle is not None]
        return self.items

    async def add(self, client: Client, node_ids: Iterable[str], config: MonitorConfig) -> list[MonitoredItem]:
        if self._subscription is None:
            raise RuntimeError("No monitor is running.")
        settings = config.normalised()
        nodes = [client.get_node(node_reader.parse_node_id(node_id)) for node_id in node_ids]
        result = await self._subscription.subscribe_data_change(
            nodes,
            queuesize=settings.queue_size,
            sampling_interval=settings.sampling_interval_ms,
        )
        added = _items_from_result(nodes, result)
        self._items.extend(added)
        self._handles.extend(item.server_handle for item in added if item.server_handle is not None)
        return added

    async def stop(self) -> None:
        subscription = self._subscription
        self._subscription = None
        handles = list(self._handles)
        self._handles = []
        self._items = []
        if subscription is None:
            return
        try:
            if handles:
                await subscription.unsubscribe(handles)
        except Exception as exc:  # pragma: no cover - teardown is best effort
            _logger.debug("Unsubscribing the monitored items reported: %s", exc)
        try:
            await subscription.delete()
        except Exception as exc:  # pragma: no cover
            _logger.debug("Deleting the subscription reported: %s", exc)


def _items_from_result(nodes: list[Any], result: Any) -> list[MonitoredItem]:
    """Map the per-node answer (handle or StatusCode) onto item facts."""
    entries = result if isinstance(result, list) else [result]
    items: list[MonitoredItem] = []
    for node, entry in zip(nodes, entries, strict=False):
        node_id = node.nodeid.to_string()
        if isinstance(entry, ua.StatusCode):
            items.append(MonitoredItem(node_id, ok=False, status=status_name(entry)))
        else:
            items.append(MonitoredItem(node_id, ok=True, status="Good", server_handle=int(entry)))
    if len(entries) < len(nodes):
        for node in nodes[len(entries) :]:
            items.append(
                MonitoredItem(node.nodeid.to_string(), ok=False, status="BadNoResult")
            )
    return items


__all__ = ["LiveMonitor", "SampleCallback"]
