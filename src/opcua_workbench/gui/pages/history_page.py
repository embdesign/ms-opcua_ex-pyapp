"""History page: one raw history read of one node, on demand.

The page reads when the operator presses Read, shows the stored values with the
timestamps and statuses the server attached, and names every limit: a refused
window, an empty window and a continuation point are all stated instead of being
presented as a complete history.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta

from PySide6.QtCore import QAbstractTableModel, QDateTime, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDateTimeEdit,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...defaults import (
    DEFAULT_HISTORY_NUM_VALUES,
    MAX_HISTORY_NUM_VALUES,
    MIN_HISTORY_NUM_VALUES,
)
from ...errors import InvalidNodeIdError
from ...models import HistoryQuery, HistoryResult, HistorySample, clean_node_id, isoformat, utc_now
from ...trend import build_trend_series
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import OptionsRow, TabNotice
from ..table_clipboard import install_table_copy
from ..trend_chart import TrendChart
from .binding import bind_context

SUMMARY = "Read the stored values of one node, once per press."
DETAIL = (
    "One HistoryRead per press with a bounded value count, over all stored values unless a time "
    "window is ticked. The table shows the values, their own status and their timestamps; a refused "
    "window, an empty window or a server that has more values is named, never hidden."
)

COLUMNS = ("Timestamp", "Value", "Status")


def _utc_from_edit(edit: QDateTimeEdit) -> datetime:
    """The edited QDateTime as an unambiguous UTC datetime."""
    return datetime.fromtimestamp(edit.dateTime().toSecsSinceEpoch(), UTC)


def _set_edit(edit: QDateTimeEdit, value: datetime) -> None:
    # QDateTime(py_datetime) interprets an aware datetime as local time; the epoch
    # is the only unambiguous hand-off, so the displayed value is the right instant.
    edit.setDateTime(QDateTime.fromSecsSinceEpoch(int(value.timestamp())))


class HistoryTableModel(QAbstractTableModel):
    """The values of the last read, oldest first (as the server returned them)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[HistorySample] = []

    def set_samples(self, samples: tuple[HistorySample, ...]) -> None:
        self.beginResetModel()
        self._rows = list(samples)
        self.endResetModel()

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
            values = (isoformat(sample.source_timestamp) or "no timestamp", sample.value_text, sample.status)
            return values[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return sample.line()
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return COLUMNS[section] if orientation == Qt.Orientation.Horizontal else section + 1

    def samples(self) -> list[HistorySample]:
        return list(self._rows)


class HistoryPage(QWidget):
    """Node, window, value bound and the read result."""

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
        self._result: HistoryResult | None = None
        self._handle: TaskHandle | None = None

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.node_edit = QLineEdit(self)
        self.node_edit.setPlaceholderText("NodeId with history, e.g. ns=2;s=Temperature")
        self.node_edit.returnPressed.connect(self.read)

        now = utc_now()
        self.window_check = QCheckBox("Limit to a time window", self)
        self.window_check.setChecked(False)
        self.window_check.toggled.connect(self._on_window_toggled)
        self.start_edit = QDateTimeEdit(self)
        _set_edit(self.start_edit, now - timedelta(hours=1))
        self.start_edit.setCalendarPopup(True)
        self.end_edit = QDateTimeEdit(self)
        _set_edit(self.end_edit, now)
        self.end_edit.setCalendarPopup(True)
        self.num_spin = QSpinBox(self)
        self.num_spin.setRange(MIN_HISTORY_NUM_VALUES, MAX_HISTORY_NUM_VALUES)
        self.num_spin.setValue(DEFAULT_HISTORY_NUM_VALUES)
        self.num_spin.setSuffix(" values")
        self.num_spin.valueChanged.connect(self._refresh_options_summary)

        self.options = OptionsRow("History options", self)
        self.options.add(self.window_check)
        self.options.add(QLabel("from", self))
        self.options.add(self.start_edit)
        self.options.add(QLabel("to", self))
        self.options.add(self.end_edit)
        self.options.add(self.num_spin)
        self.options.add_stretch()
        self._on_window_toggled(False)

        self.read_button = QPushButton("Read history", self)
        self.read_button.clicked.connect(self.read)
        self.refresh_button = QPushButton("Refresh", self)
        self.refresh_button.clicked.connect(self.read)
        self.refresh_button.setEnabled(False)
        self.last_hour_button = QPushButton("Last hour", self)
        self.last_hour_button.clicked.connect(self._on_last_hour)

        actions = QHBoxLayout()
        actions.addWidget(self.read_button)
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.last_hour_button)
        actions.addStretch(1)

        self.model = HistoryTableModel(self)
        self.view = QTableView(self)
        self.view.setAccessibleName("History values")
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        install_table_copy(self.view)

        self.chart = TrendChart(self)

        self.problems_label = QLabel("", self)
        self.problems_label.setObjectName("mutedLabel")
        self.problems_label.setWordWrap(True)
        self.status_label = QLabel("Connect a session, name a node, then Read history.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        form = QHBoxLayout()
        form.addWidget(QLabel("Node", self))
        form.addWidget(self.node_edit, 1)
        layout.addLayout(form)
        layout.addWidget(self.options)
        layout.addLayout(actions)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.chart, 1)
        layout.addWidget(self.problems_label)
        layout.addWidget(self.status_label)

        bind_context(self, manager, context)
        self._refresh_options_summary()

    # -- facts ------------------------------------------------------------
    @property
    def result(self) -> HistoryResult | None:
        return self._result

    def node_id(self) -> str:
        return self.node_edit.text().strip()

    def set_node(self, node_id: str) -> bool:
        try:
            cleaned = clean_node_id(node_id)
        except InvalidNodeIdError as exc:
            self._set_status(str(exc))
            return False
        self.node_edit.setText(cleaned)
        return True

    def query(self) -> HistoryQuery:
        if not self.window_check.isChecked():
            return HistoryQuery(num_values=int(self.num_spin.value())).normalised()
        return HistoryQuery(
            start=_utc_from_edit(self.start_edit),
            end=_utc_from_edit(self.end_edit),
            num_values=int(self.num_spin.value()),
        ).normalised()

    def set_context(self, context: SessionContext | None) -> None:
        if self._context is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                self._context.connection_changed.disconnect(self._on_connection_changed)
        self._context = context
        if context is not None:
            context.connection_changed.connect(self._on_connection_changed)
        self._refresh_controls()
        if context is None or not context.is_connected:
            self._set_status("Connect a session, name a node, then Read history.")

    def _on_connection_changed(self, _connection: object | None) -> None:
        self._refresh_controls()

    def _on_last_hour(self) -> None:
        now = utc_now()
        self.window_check.setChecked(True)
        _set_edit(self.start_edit, now - timedelta(hours=1))
        _set_edit(self.end_edit, now)
        self._refresh_options_summary()

    def _on_window_toggled(self, enabled: bool) -> None:
        self.start_edit.setEnabled(enabled)
        self.end_edit.setEnabled(enabled)
        self._refresh_options_summary()

    # -- read -------------------------------------------------------------
    def read(self) -> TaskHandle | None:
        context = self._manager.active
        if context is None or not context.is_connected:
            self._set_status("Connect a session before reading history.")
            return None
        try:
            node_id = clean_node_id(self.node_id())
        except InvalidNodeIdError as exc:
            self._set_status(str(exc))
            return None
        self.node_edit.setText(node_id)
        query = self.query()
        if query.start is not None and query.end is not None and query.start > query.end:
            self._set_status("The start of the window is after its end; nothing was read.")
            return None
        self._set_status(f"Reading the history of {node_id} ({query.describe()})…")
        self._handle = self._runner.submit(
            lambda: context.service.read_history(node_id, query),
            on_done=self._on_read,
            on_error=self._on_error,
        )
        self._refresh_controls()
        return self._handle

    def _on_read(self, result: HistoryResult) -> None:
        self._result = result
        self.model.set_samples(result.samples)
        series = build_trend_series(result)
        self.chart.set_series(series)
        problems = list(result.problems) + list(series.problems)
        self.problems_label.setText("\n".join(problems))
        self._set_status(f"{result.node_id}: {result.summary()}.")
        self.refresh_button.setEnabled(True)

    def _on_error(self, message: str) -> None:
        self._set_status(f"Reading history failed: {message}")
        self._refresh_controls()

    # -- state ------------------------------------------------------------
    def _refresh_options_summary(self) -> None:
        if not self.window_check.isChecked():
            scope = "all stored values"
        else:
            scope = f"{_utc_from_edit(self.start_edit).isoformat()} … {_utc_from_edit(self.end_edit).isoformat()}"
        parts = [scope]
        if int(self.num_spin.value()) != DEFAULT_HISTORY_NUM_VALUES:
            parts.append(f"at most {self.num_spin.value()} values")
        self.options.set_active(", ".join(parts))

    def _refresh_controls(self) -> None:
        context = self._manager.active
        connected = context is not None and context.is_connected
        self.read_button.setEnabled(connected)
        self.refresh_button.setEnabled(connected and self._result is not None)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self._handle is not None and self._handle.is_active:
            self._handle.cancel()


__all__ = ["HistoryPage", "HistoryTableModel"]
