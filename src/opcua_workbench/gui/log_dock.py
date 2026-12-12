"""Log dock: a bounded, model-backed view of the log bus.

The bus is Qt-free and may emit from the asyncua thread; the dock re-emits through
a Qt signal so the model is only ever touched on the GUI thread.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..defaults import DEFAULT_LOG_KEEP_ROWS
from ..logging_setup import LogBus, LogEntry
from .async_runner import AsyncRunner
from .table_clipboard import install_copy_support
from .theme import monospace_font


class LogListModel(QAbstractListModel):
    """Newest-last bounded list of redacted log entries."""

    def __init__(self, capacity: int = DEFAULT_LOG_KEEP_ROWS, parent=None) -> None:
        super().__init__(parent)
        self.capacity = max(1, int(capacity))
        self._entries: list[LogEntry] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return len(self._entries)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self._entries):
            return None
        entry = self._entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.line()
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{entry.logger} · {entry.level}"
        return None

    def append_entry(self, entry: LogEntry) -> None:
        overflow = max(0, len(self._entries) + 1 - self.capacity)
        if overflow:
            self.beginRemoveRows(QModelIndex(), 0, overflow - 1)
            del self._entries[:overflow]
            self.endRemoveRows()
        row = len(self._entries)
        self.beginInsertRows(QModelIndex(), row, row)
        self._entries.append(entry)
        self.endInsertRows()

    def clear(self) -> None:
        if not self._entries:
            return
        self.beginResetModel()
        self._entries.clear()
        self.endResetModel()

    def entries(self) -> list[LogEntry]:
        return list(self._entries)


def write_log_file(path: str, entries: list[LogEntry]) -> None:
    """Blocking writer; call it through ``AsyncRunner.submit_call``."""
    text = "\n".join(entry.line() for entry in entries)
    Path(path).write_text(text + ("\n" if text else ""), encoding="utf-8")


class LogDock(QWidget):
    """Log view with filter, clear, copy and export."""

    entry_received = Signal(object)

    def __init__(self, log_bus: LogBus, runner: AsyncRunner, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("logDockPanel")
        self._log_bus = log_bus
        self._runner = runner

        self.model = LogListModel(parent=self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(0)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Filter log lines…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self.proxy.setFilterFixedString)

        self.count_label = QLabel("0 line(s)", self)
        self.count_label.setObjectName("mutedLabel")

        self.clear_button = QPushButton("Clear", self)
        self.clear_button.clicked.connect(self._on_clear)
        self.copy_button = QPushButton("Copy", self)
        self.copy_button.clicked.connect(self._on_copy)
        self.export_button = QPushButton("Export…", self)
        self.export_button.clicked.connect(self._on_export)

        self.view = QListView(self)
        self.view.setModel(self.proxy)
        self.view.setUniformItemSizes(True)
        self.view.setFont(monospace_font())
        self.view.setSelectionMode(QListView.SelectionMode.ExtendedSelection)
        install_copy_support(self.view)

        toolbar = QHBoxLayout()
        toolbar.addWidget(self.filter_edit, 1)
        toolbar.addWidget(self.count_label)
        toolbar.addWidget(self.clear_button)
        toolbar.addWidget(self.copy_button)
        toolbar.addWidget(self.export_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(toolbar)
        layout.addWidget(self.view, 1)

        for entry in self._log_bus.snapshot():
            self.model.append_entry(entry)
        self.entry_received.connect(self._on_entry)
        self._unsubscribe = self._log_bus.subscribe(self.entry_received.emit)
        self._update_count()

    # -- receiving --------------------------------------------------------
    def _on_entry(self, entry: LogEntry) -> None:
        self.model.append_entry(entry)
        self._update_count()
        self.view.scrollToBottom()

    def _update_count(self) -> None:
        shown = self.proxy.rowCount()
        total = self.model.rowCount()
        text = f"{total} line(s)" if shown == total else f"{shown} of {total} line(s)"
        self.count_label.setText(text)

    # -- actions ----------------------------------------------------------
    def _on_clear(self) -> None:
        self.model.clear()
        self._update_count()

    def _on_copy(self) -> None:
        indexes = self.view.selectionModel().selectedIndexes() if self.view.selectionModel() else []
        lines = [str(index.data(Qt.ItemDataRole.DisplayRole)) for index in indexes]
        if not lines:
            return
        from PySide6.QtGui import QGuiApplication

        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText("\n".join(lines))

    def _on_export(self) -> None:
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export the log", "workbench.log", "Log files (*.log);;Text files (*.txt)"
        )
        if not path:
            return
        self._runner.submit_call(write_log_file, path, self.model.entries())

    def shutdown(self) -> None:
        with_context = getattr(self, "_unsubscribe", None)
        if callable(with_context):
            with_context()
            self._unsubscribe = None
