"""Condition state page: one read of the standard condition components.

The read happens when the operator presses Read (or Refresh). Nothing is tracked,
nothing is subscribed and nothing is written; a component the node does not
expose is listed as *not exposed*, and a state that could not be read names its
StatusCode instead of showing a plausible value.
"""

from __future__ import annotations

import contextlib

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...errors import InvalidNodeIdError
from ...models import ConditionState, clean_node_id, describe_condition_value
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from ..table_clipboard import install_table_copy
from .binding import bind_context

SUMMARY = "Read the acknowledged/confirmed/enabled state of a condition node once."
DETAIL = (
    "One read on demand: the standard condition components and their Id properties are browsed and "
    "read once. The page never tracks a state, never infers it from an event, never subscribes and "
    "never writes; a component the node does not expose reads as not exposed, never as false."
)

COLUMNS = ("Fact", "Value")


class ConditionFactModel(QAbstractTableModel):
    """The four state facts of the node that was read last."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._facts: tuple[tuple[str, bool | None], ...] = ()
        self._line = ""

    def set_state(self, state: ConditionState | None) -> None:
        self.beginResetModel()
        self._facts = state.facts() if state is not None else ()
        self._line = state.line() if state is not None else ""
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return len(self._facts)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return len(COLUMNS)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self._facts):
            return None
        name, value = self._facts[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return (name, describe_condition_value(value))[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._line
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return COLUMNS[section] if orientation == Qt.Orientation.Horizontal else section + 1

    def facts(self) -> tuple[tuple[str, bool | None], ...]:
        return self._facts


class ConditionPage(QWidget):
    """Node field, Read/Refresh and the state facts of the last read."""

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
        self._state: ConditionState | None = None
        self._handle: TaskHandle | None = None

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.node_edit = QLineEdit(self)
        self.node_edit.setPlaceholderText("Condition node, e.g. ns=2;s=DemoAlarm")
        self.node_edit.returnPressed.connect(self.read)
        self.read_button = QPushButton("Read state", self)
        self.read_button.clicked.connect(self.read)
        self.refresh_button = QPushButton("Refresh", self)
        self.refresh_button.clicked.connect(self.read)
        self.refresh_button.setEnabled(False)

        row = QHBoxLayout()
        row.addWidget(QLabel("Condition node", self))
        row.addWidget(self.node_edit, 1)
        row.addWidget(self.read_button)
        row.addWidget(self.refresh_button)

        self.model = ConditionFactModel(self)
        self.view = QTableView(self)
        self.view.setAccessibleName("Condition state facts")
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        install_table_copy(self.view)

        self.problems_label = QLabel("", self)
        self.problems_label.setObjectName("mutedLabel")
        self.problems_label.setWordWrap(True)
        self.status_label = QLabel("Connect a session, name a condition node, then Read state.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addLayout(row)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.problems_label)
        layout.addWidget(self.status_label)

        bind_context(self, manager, context)

    # -- facts ------------------------------------------------------------
    @property
    def state(self) -> ConditionState | None:
        return self._state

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

    def set_context(self, context: SessionContext | None) -> None:
        if self._context is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                self._context.connection_changed.disconnect(self._on_connection_changed)
        self._context = context
        if context is not None:
            context.connection_changed.connect(self._on_connection_changed)
        self._refresh_controls()
        if context is None or not context.is_connected:
            self._set_status("Connect a session, name a condition node, then Read state.")

    def _on_connection_changed(self, _connection: object | None) -> None:
        self._refresh_controls()

    # -- read -------------------------------------------------------------
    def read(self) -> TaskHandle | None:
        context = self._manager.active
        if context is None or not context.is_connected:
            self._set_status("Connect a session before reading a condition state.")
            return None
        try:
            node_id = clean_node_id(self.node_id())
        except InvalidNodeIdError as exc:
            self._set_status(str(exc))
            return None
        self.node_edit.setText(node_id)
        self._set_status(f"Reading the condition state of {node_id} once…")
        self._handle = self._runner.submit(
            lambda: context.service.read_condition_states([node_id]),
            on_done=self._on_read,
            on_error=self._on_error,
        )
        self._refresh_controls()
        return self._handle

    def _on_read(self, states: list[ConditionState]) -> None:
        state = states[0] if states else None
        self._state = state
        self.model.set_state(state)
        if state is None:
            self.problems_label.clear()
            self._set_status("The server returned no condition state.")
            self._refresh_controls()
            return
        self.problems_label.setText(state.problem_text())
        exposed = sum(1 for _name, value in state.facts() if value is not None)
        self._set_status(
            f"{state.label()} read once: {exposed} of {len(state.facts())} fact(s) exposed, "
            f"{len(state.problems)} problem(s)."
        )
        self.refresh_button.setEnabled(True)

    def _on_error(self, message: str) -> None:
        self._set_status(f"Reading the condition state failed: {message}")
        self._refresh_controls()

    # -- state ------------------------------------------------------------
    def _refresh_controls(self) -> None:
        context = self._manager.active
        connected = context is not None and context.is_connected
        self.read_button.setEnabled(connected)
        self.refresh_button.setEnabled(connected and self._state is not None)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self._handle is not None and self._handle.is_active:
            self._handle.cancel()


__all__ = ["ConditionFactModel", "ConditionPage"]
