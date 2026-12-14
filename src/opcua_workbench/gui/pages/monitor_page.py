"""Live monitor page: user-started subscription over selected nodes.

Monitoring starts only when the operator presses Start, runs as one subscription,
and every notification is shown with the status the server attached to it. The
table is bounded by the configured keep-rows and drops the oldest row first.
"""

from __future__ import annotations

import contextlib

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...defaults import (
    DEFAULT_MONITOR_KEEP_ROWS,
    DEFAULT_MONITOR_QUEUE_SIZE,
    DEFAULT_PUBLISHING_INTERVAL_MS,
    DEFAULT_SAMPLING_INTERVAL_MS,
    MAX_MONITOR_KEEP_ROWS,
    MAX_MONITOR_QUEUE_SIZE,
    MAX_PUBLISHING_INTERVAL_MS,
    MAX_SAMPLING_INTERVAL_MS,
    MIN_PUBLISHING_INTERVAL_MS,
    MIN_SAMPLING_INTERVAL_MS,
)
from ...errors import InvalidNodeIdError
from ...models import ConnectionInfo, MonitorConfig, MonitoredItem, MonitorSample, clean_node_id, isoformat
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import OptionsRow, TabNotice
from ..table_clipboard import install_table_copy
from .binding import bind_context

SUMMARY = "Subscribe to the selected nodes and watch every notification the server sends."
DETAIL = (
    "One user-started subscription. The page never polls and never retries; a refused node is "
    "listed with its StatusCode, and the table keeps only the configured number of rows."
)

COLUMNS = ("Received", "Node", "Value", "Status", "Source time")


class MonitorTableModel(QAbstractTableModel):
    """Bounded newest-last notification table."""

    def __init__(self, capacity: int = DEFAULT_MONITOR_KEEP_ROWS, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[MonitorSample] = []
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
        sample = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            values = (
                sample.received_at.astimezone().strftime("%H:%M:%S.%f")[:-3],
                sample.node_id,
                sample.value_text,
                sample.status,
                isoformat(sample.source_timestamp) or "",
            )
            return values[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return sample.line()
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return COLUMNS[section] if orientation == Qt.Orientation.Horizontal else section + 1

    def append(self, sample: MonitorSample) -> None:
        if len(self._rows) >= self._capacity:
            self.beginRemoveRows(QModelIndex(), 0, 0)
            del self._rows[0]
            self.endRemoveRows()
        row = len(self._rows)
        self.beginInsertRows(QModelIndex(), row, row)
        self._rows.append(sample)
        self.endInsertRows()

    def clear(self) -> None:
        if not self._rows:
            return
        self.beginResetModel()
        self._rows.clear()
        self.endResetModel()

    def samples(self) -> list[MonitorSample]:
        return list(self._rows)


class MonitorPage(QWidget):
    """Node list, monitor bounds, Start/Stop and the bounded table."""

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
        self._monitoring = False
        self._items: list[MonitoredItem] = []
        self._handle: TaskHandle | None = None
        self._key = ""

        notice = TabNotice(SUMMARY, DETAIL, self)
        self._tap_provider: object = None

        self.node_edit = QLineEdit(self)
        self.node_edit.setPlaceholderText("NodeId, e.g. ns=2;s=Temperature")
        self.add_button = QPushButton("Add", self)
        self.add_button.clicked.connect(self._on_add_clicked)
        self.remove_button = QPushButton("Remove", self)
        self.remove_button.clicked.connect(self._on_remove_clicked)
        self.nodes = QListWidget(self)
        self.nodes.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)

        self.publishing_spin = QSpinBox(self)
        self.publishing_spin.setRange(int(MIN_PUBLISHING_INTERVAL_MS), int(MAX_PUBLISHING_INTERVAL_MS))
        self.publishing_spin.setValue(int(DEFAULT_PUBLISHING_INTERVAL_MS))
        self.publishing_spin.setSuffix(" ms")
        self.sampling_spin = QSpinBox(self)
        self.sampling_spin.setRange(int(MIN_SAMPLING_INTERVAL_MS), int(MAX_SAMPLING_INTERVAL_MS))
        self.sampling_spin.setValue(int(DEFAULT_SAMPLING_INTERVAL_MS))
        self.sampling_spin.setSuffix(" ms")
        self.queue_spin = QSpinBox(self)
        self.queue_spin.setRange(1, MAX_MONITOR_QUEUE_SIZE)
        self.queue_spin.setValue(DEFAULT_MONITOR_QUEUE_SIZE)
        self.keep_spin = QSpinBox(self)
        self.keep_spin.setRange(1, MAX_MONITOR_KEEP_ROWS)
        self.keep_spin.setValue(DEFAULT_MONITOR_KEEP_ROWS)
        self.keep_spin.setSuffix(" rows")
        for spin in (self.publishing_spin, self.sampling_spin, self.queue_spin, self.keep_spin):
            spin.valueChanged.connect(self._refresh_options_summary)

        self.options = OptionsRow("Monitor options", self)
        self.options.add(QLabel("publishing", self))
        self.options.add(self.publishing_spin)
        self.options.add(QLabel("sampling", self))
        self.options.add(self.sampling_spin)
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

        add_row = QHBoxLayout()
        add_row.addWidget(self.node_edit, 1)
        add_row.addWidget(self.add_button)
        add_row.addWidget(self.remove_button)

        self.model = MonitorTableModel(parent=self)
        self.view = QTableView(self)
        self.view.setAccessibleName("Live monitor samples")
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        install_table_copy(self.view)

        self.items_label = QLabel("", self)
        self.items_label.setObjectName("mutedLabel")
        self.items_label.setWordWrap(True)
        self.status_label = QLabel("Connect a session, add nodes, then Start.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addLayout(add_row)
        layout.addWidget(self.nodes, 1)
        layout.addWidget(self.options)
        layout.addLayout(actions)
        layout.addWidget(self.view, 3)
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
    def is_monitoring(self) -> bool:
        return self._monitoring

    def node_ids(self) -> list[str]:
        return [self.nodes.item(index).text() for index in range(self.nodes.count())]

    def set_context(self, context: SessionContext | None) -> None:
        if self._context is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                self._context.connection_changed.disconnect(self._on_connection_changed)
        self._context = context
        if context is not None:
            context.connection_changed.connect(self._on_connection_changed)
        self._refresh_controls()
        if context is None or not context.is_connected:
            if self._monitoring:
                self._monitoring = False
                self._set_status("Monitoring stopped because the session is not connected.")
            else:
                self._set_status("Connect a session, add nodes, then Start.")

    def _on_connection_changed(self, connection: ConnectionInfo | None) -> None:
        self._refresh_controls()
        if connection is None and self._monitoring:
            self._monitoring = False
            self._set_status("Monitoring stopped because the session disconnected.")

    # -- nodes ------------------------------------------------------------
    def add_node(self, node_id: str) -> bool:
        try:
            cleaned = clean_node_id(node_id)
        except InvalidNodeIdError as exc:
            self._set_status(str(exc))
            return False
        if cleaned in self.node_ids():
            self._set_status(f"{cleaned} is already in the list.")
            return False
        self.nodes.addItem(cleaned)
        self._set_status(f"{cleaned} added. Press Start to subscribe.")
        self._refresh_controls()
        return True

    def _on_add_clicked(self) -> None:
        if self.add_node(self.node_edit.text()):
            self.node_edit.clear()

    def _on_remove_clicked(self) -> None:
        for item in self.nodes.selectedItems():
            self.nodes.takeItem(self.nodes.row(item))
        self._refresh_controls()

    # -- monitoring -------------------------------------------------------
    def config(self) -> MonitorConfig:
        return MonitorConfig(
            publishing_interval_ms=float(self.publishing_spin.value()),
            sampling_interval_ms=float(self.sampling_spin.value()),
            queue_size=int(self.queue_spin.value()),
            keep_rows=int(self.keep_spin.value()),
        ).normalised()

    def start(self) -> TaskHandle | None:
        context = self._manager.active
        if context is None or not context.is_connected:
            self._set_status("Connect a session before monitoring.")
            return None
        node_ids = self.node_ids()
        if not node_ids:
            self._set_status("Add at least one node before starting.")
            return None
        settings = self.config()
        self.model.set_capacity(settings.keep_rows)
        self.model.clear()
        self._items = []
        self.items_label.clear()
        key = f"monitor:{context.session_id}"
        self._key = key
        progress = self._runner.progress_callback(key)
        # Samples keep arriving after start_monitor returns, so the listener must
        # outlive the task's completion callback.
        self._runner.listen(key, self._on_sample)
        self._set_status(f"Starting one subscription for {len(node_ids)} node(s): {settings.describe()}…")
        self._handle = self._runner.submit(
            lambda: context.service.start_monitor(node_ids, settings, emit=progress),
            key=key,
            on_done=self._on_started,
            on_error=self._on_error,
        )
        self._refresh_controls()
        return self._handle

    def _on_started(self, items: list[MonitoredItem]) -> None:
        self._items = list(items)
        self._monitoring = True
        ok = [item for item in self._items if item.ok]
        refused = [item for item in self._items if not item.ok]
        lines = [f"{len(ok)} item(s) subscribed."]
        lines.extend(f"refused: {item.label()}" for item in refused)
        self.items_label.setText("\n".join(lines))
        self._refresh_controls()
        self._set_status(f"Monitoring {len(ok)} node(s); {len(refused)} refused.")

    def _on_sample(self, sample: MonitorSample) -> None:
        tap = self._tap()
        if tap is not None:
            tap.note_value(sample)
        self.model.append(sample)
        self.items_label.setText(
            f"{self.model.rowCount()} notification(s) shown of {self.model.rowCount()} received "
            f"({len(self._items)} item(s), keep {self.keep_spin.value()})"
        )

    def stop(self) -> TaskHandle | None:
        context = self._manager.active
        if context is None or not self._monitoring:
            return None
        self._set_status("Stopping the subscription…")
        return self._runner.submit(
            context.service.stop_monitor,
            on_done=self._on_stopped,
            on_error=self._on_error,
        )

    def _on_stopped(self, _result: object = None) -> None:
        self._monitoring = False
        self._runner.unlisten(self._key)
        self._refresh_controls()
        self._set_status("Monitor stopped. No subscription remains.")

    def _on_error(self, message: str) -> None:
        self._monitoring = False
        self._runner.unlisten(self._key)
        self._refresh_controls()
        self._set_status(f"Monitoring failed: {message}")

    def _on_clear(self) -> None:
        self.model.clear()
        self.items_label.clear()

    # -- state ------------------------------------------------------------
    def _refresh_options_summary(self) -> None:
        settings = self.config()
        defaults = MonitorConfig().normalised()
        parts = []
        if settings.publishing_interval_ms != defaults.publishing_interval_ms:
            parts.append(f"publishing {settings.publishing_interval_ms:g} ms")
        if settings.sampling_interval_ms != defaults.sampling_interval_ms:
            parts.append(f"sampling {settings.sampling_interval_ms:g} ms")
        if settings.queue_size != defaults.queue_size:
            parts.append(f"queue {settings.queue_size}")
        if settings.keep_rows != defaults.keep_rows:
            parts.append(f"keep {settings.keep_rows}")
        self.options.set_active(", ".join(parts))

    def _refresh_controls(self) -> None:
        context = self._manager.active
        connected = context is not None and context.is_connected
        self.start_button.setEnabled(connected and not self._monitoring)
        self.stop_button.setEnabled(self._monitoring)
        self.add_button.setEnabled(True)
        self.remove_button.setEnabled(True)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self._handle is not None and self._handle.is_active:
            self._handle.cancel()
        self._runner.unlisten(self._key)


__all__ = ["MonitorPage", "MonitorTableModel"]
