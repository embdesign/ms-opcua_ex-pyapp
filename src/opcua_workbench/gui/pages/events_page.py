"""Live events page: user-started event subscription on one notifier node.

The subscription starts only when the operator presses Start, runs once per
session and shows every notification with the fields the server filled in. The
table is bounded by the configured keep-rows; the selected event's complete
field list stays readable below it, so nothing is lost to a narrow column.
"""

from __future__ import annotations

import contextlib

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...defaults import (
    DEFAULT_EVENT_KEEP_ROWS,
    DEFAULT_EVENT_QUEUE_SIZE,
    DEFAULT_PUBLISHING_INTERVAL_MS,
    MAX_EVENT_KEEP_ROWS,
    MAX_EVENT_QUEUE_SIZE,
    MAX_PUBLISHING_INTERVAL_MS,
    MIN_PUBLISHING_INTERVAL_MS,
)
from ...errors import InvalidNodeIdError
from ...models import ConnectionInfo, EventConfig, EventRecord, clean_node_id, isoformat
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import OptionsRow, TabNotice
from ..table_clipboard import install_table_copy
from .binding import bind_context

SUMMARY = "Subscribe to the events of one notifier node and read every field the server sends."
DETAIL = (
    "One user-started event subscription, normally on the Server object (i=2253). The page never "
    "polls and never retries; a field the server did not fill in is shown as not stated, and the "
    "table keeps only the configured number of rows."
)

#: ``i=2253`` is the Server object — the notifier most servers emit events from.
DEFAULT_SOURCE_NODE = "i=2253"

COLUMNS = ("Received", "Time", "Severity", "Source", "Message", "Type")


class EventTableModel(QAbstractTableModel):
    """Bounded newest-last event table."""

    def __init__(self, capacity: int = DEFAULT_EVENT_KEEP_ROWS, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[EventRecord] = []
        self._capacity = max(1, int(capacity))

    def set_capacity(self, capacity: int) -> None:
        self._capacity = max(1, int(capacity))
        overflow = len(self._rows) - self._capacity
        if overflow > 0:
            self.beginRemoveRows(QModelIndex(), 0, overflow - 1)
            del self._rows[:overflow]
            self.endRemoveRows()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return len(COLUMNS)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self._rows):
            return None
        record = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            values = (
                record.received_at.astimezone().strftime("%H:%M:%S"),
                isoformat(record.event_time) or "not stated",
                record.severity_text(),
                record.source_text(),
                record.message,
                record.event_type,
            )
            return values[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return record.line()
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return COLUMNS[section] if orientation == Qt.Orientation.Horizontal else section + 1

    def append(self, record: EventRecord) -> None:
        if len(self._rows) >= self._capacity:
            self.beginRemoveRows(QModelIndex(), 0, 0)
            del self._rows[0]
            self.endRemoveRows()
        row = len(self._rows)
        self.beginInsertRows(QModelIndex(), row, row)
        self._rows.append(record)
        self.endInsertRows()

    def clear(self) -> None:
        if not self._rows:
            return
        self.beginResetModel()
        self._rows.clear()
        self.endResetModel()

    def records(self) -> list[EventRecord]:
        return list(self._rows)


class EventsPage(QWidget):
    """Source node, event bounds, Start/Stop and the bounded table."""

    status_changed = Signal(str)

    def __init__(
        self,
        runner: AsyncRunner,
        manager: SessionManager,
        parent: QWidget | None = None,
        *,
        context: SessionContext | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._manager = manager
        self._context: SessionContext | None = None
        self._listening = False
        self._handle: TaskHandle | None = None
        self._key = ""

        notice = TabNotice(SUMMARY, DETAIL, self)
        self._tap_provider: object = None

        self.source_edit = QLineEdit(DEFAULT_SOURCE_NODE, self)
        self.source_edit.setPlaceholderText(f"NodeId of an event notifier, e.g. {DEFAULT_SOURCE_NODE}")

        self.publishing_spin = QSpinBox(self)
        self.publishing_spin.setRange(int(MIN_PUBLISHING_INTERVAL_MS), int(MAX_PUBLISHING_INTERVAL_MS))
        self.publishing_spin.setValue(int(DEFAULT_PUBLISHING_INTERVAL_MS))
        self.publishing_spin.setSuffix(" ms")
        self.queue_spin = QSpinBox(self)
        self.queue_spin.setRange(1, MAX_EVENT_QUEUE_SIZE)
        self.queue_spin.setValue(DEFAULT_EVENT_QUEUE_SIZE)
        self.keep_spin = QSpinBox(self)
        self.keep_spin.setRange(1, MAX_EVENT_KEEP_ROWS)
        self.keep_spin.setValue(DEFAULT_EVENT_KEEP_ROWS)
        self.keep_spin.setSuffix(" rows")
        for spin in (self.publishing_spin, self.queue_spin, self.keep_spin):
            spin.valueChanged.connect(self._refresh_options_summary)

        self.options = OptionsRow("Event options", self)
        self.options.add(QLabel("publishing", self))
        self.options.add(self.publishing_spin)
        self.options.add(QLabel("queue", self))
        self.options.add(self.queue_spin)
        self.options.add(self.keep_spin)
        self.options.add_stretch()

        self.start_button = QPushButton("Start", self)
        self.start_button.clicked.connect(self.start)
        self.stop_button = QPushButton("Stop", self)
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.setEnabled(False)
        self.clear_button = QPushButton("Clear", self)
        self.clear_button.clicked.connect(self._on_clear)

        actions = QHBoxLayout()
        actions.addWidget(self.start_button)
        actions.addWidget(self.stop_button)
        actions.addWidget(self.clear_button)
        actions.addStretch(1)

        self.model = EventTableModel(parent=self)
        self.view = QTableView(self)
        self.view.setAccessibleName("Live events")
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        install_table_copy(self.view)
        self.view.selectionModel().selectionChanged.connect(self._on_selection_changed)

        self.details_view = QPlainTextEdit(self)
        self.details_view.setReadOnly(True)
        self.details_view.setPlaceholderText("Select an event to read every field the server sent.")
        self.details_view.setMinimumHeight(90)

        self.items_label = QLabel("", self)
        self.items_label.setObjectName("mutedLabel")
        self.items_label.setWordWrap(True)
        self.status_label = QLabel("Connect a session, choose a notifier node, then Start.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addWidget(QLabel("Event notifier", self))
        layout.addWidget(self.source_edit)
        layout.addWidget(self.options)
        layout.addLayout(actions)
        layout.addWidget(self.view, 3)
        layout.addWidget(self.details_view, 1)
        layout.addWidget(self.items_label)
        layout.addWidget(self.status_label)

        bind_context(self, manager, context)
        self._refresh_options_summary()
        self._refresh_controls()

    # -- facts ------------------------------------------------------------
    def set_tap_provider(self, provider) -> None:
        """The recording tap of this session (``None`` while nothing is recorded)."""
        self._tap_provider = provider

    def _tap(self):
        if self._tap_provider is None:
            return None
        return self._tap_provider()

    @property
    def is_listening(self) -> bool:
        return self._listening

    def source_node_id(self) -> str:
        return self.source_edit.text().strip()

    def set_source_node(self, node_id: str) -> bool:
        try:
            cleaned = clean_node_id(node_id)
        except InvalidNodeIdError as exc:
            self._set_status(str(exc))
            return False
        self.source_edit.setText(cleaned)
        return True

    def set_context(self, context: SessionContext | None) -> None:
        if self._context is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                self._context.connection_changed.disconnect(self._on_connection_changed)
        self._context = context
        if context is not None:
            context.connection_changed.connect(self._on_connection_changed)
        self._refresh_controls()
        if context is None or not context.is_connected:
            if self._listening:
                self._listening = False
                self._set_status("Event subscription dropped because the session is not connected.")
            else:
                self._set_status("Connect a session, choose a notifier node, then Start.")

    def _on_connection_changed(self, connection: ConnectionInfo | None) -> None:
        self._refresh_controls()
        if connection is None and self._listening:
            self._listening = False
            self._runner.unlisten(self._key)
            self._set_status("Event subscription dropped because the session disconnected.")

    # -- subscription -----------------------------------------------------
    def config(self) -> EventConfig:
        return EventConfig(
            publishing_interval_ms=float(self.publishing_spin.value()),
            queue_size=int(self.queue_spin.value()),
            keep_rows=int(self.keep_spin.value()),
        ).normalised()

    def start(self) -> TaskHandle | None:
        context = self._manager.active
        if context is None or not context.is_connected:
            self._set_status("Connect a session before subscribing to events.")
            return None
        source = self.source_node_id()
        if not source:
            self._set_status("Name the event notifier node before starting.")
            return None
        settings = self.config()
        self.model.set_capacity(settings.keep_rows)
        self.model.clear()
        self.details_view.clear()
        key = f"events:{context.session_id}"
        self._key = key
        progress = self._runner.progress_callback(key)
        # Notifications keep arriving after start_events returns, so the listener
        # must outlive the task's completion callback.
        self._runner.listen(key, self._on_event)
        self._set_status(f"Subscribing to events of {source}: {settings.describe()}…")
        self._handle = self._runner.submit(
            lambda: context.service.start_events(source, settings, emit=progress),
            key=key,
            on_done=self._on_started,
            on_error=self._on_error,
        )
        self._refresh_controls()
        return self._handle

    def _on_started(self, watched: str) -> None:
        self._listening = True
        self.items_label.setText(
            f"One event subscription on {watched}; events appear only if the server emits them."
        )
        self._refresh_controls()
        self._set_status(f"Listening for events of {watched}.")

    def _on_event(self, record: EventRecord) -> None:
        tap = self._tap()
        if tap is not None:
            tap.note_event(record)
        self.model.append(record)
        self.items_label.setText(
            f"{self.model.rowCount()} event(s) shown (keep {self.keep_spin.value()})"
        )

    def stop(self) -> TaskHandle | None:
        context = self._manager.active
        if context is None or not self._listening:
            return None
        self._set_status("Stopping the event subscription…")
        return self._runner.submit(
            context.service.stop_events,
            on_done=self._on_stopped,
            on_error=self._on_error,
        )

    def _on_stopped(self, _result: object = None) -> None:
        self._listening = False
        self._runner.unlisten(self._key)
        self._refresh_controls()
        self._set_status("Event subscription stopped. No subscription remains.")

    def _on_error(self, message: str) -> None:
        self._listening = False
        self._runner.unlisten(self._key)
        self._refresh_controls()
        self._set_status(f"Event subscription failed: {message}")

    def _on_clear(self) -> None:
        self.model.clear()
        self.details_view.clear()
        self.items_label.clear()

    def _on_selection_changed(self, *_args: object) -> None:
        rows = self.view.selectionModel().selectedRows()
        records = self.model.records()
        if not rows or rows[0].row() >= len(records):
            self.details_view.clear()
            return
        record = records[rows[0].row()]
        lines = [record.line(), "", f"received {isoformat(record.received_at)}"]
        lines.extend(f"{name}: {value}" for name, value in record.fields)
        self.details_view.setPlainText("\n".join(lines))

    # -- state ------------------------------------------------------------
    def _refresh_options_summary(self) -> None:
        settings = self.config()
        defaults = EventConfig().normalised()
        parts = []
        if settings.publishing_interval_ms != defaults.publishing_interval_ms:
            parts.append(f"publishing {settings.publishing_interval_ms:g} ms")
        if settings.queue_size != defaults.queue_size:
            parts.append(f"queue {settings.queue_size}")
        if settings.keep_rows != defaults.keep_rows:
            parts.append(f"keep {settings.keep_rows}")
        self.options.set_active(", ".join(parts))

    def _refresh_controls(self) -> None:
        context = self._manager.active
        connected = context is not None and context.is_connected
        self.start_button.setEnabled(connected and not self._listening)
        self.stop_button.setEnabled(self._listening)
        self.source_edit.setEnabled(not self._listening)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self._handle is not None and self._handle.is_active:
            self._handle.cancel()
        self._runner.unlisten(self._key)


__all__ = ["EventTableModel", "EventsPage"]
