"""Address space page: lazy tree plus the inspector hand-off."""

from __future__ import annotations

import contextlib
import functools

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ...defaults import DEFAULT_MAX_REFERENCES_PER_NODE, DEFAULT_REFERENCE_TYPE_ID
from ...errors import InvalidNodeIdError
from ...models import BrowseOptions, ChildEntry, ConnectionInfo, clean_node_id
from ..async_runner import AsyncRunner, TaskHandle
from ..browser_model import NODE_ID_ROLE, NodeTreeModel
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import OptionsRow, TabNotice
from ..table_clipboard import install_tree_copy
from .binding import bind_context

SUMMARY = "Browse the hierarchy from a start node; select a node to inspect its attributes and value."
DETAIL = (
    "Children are read on demand with explicit continuation points. The start node and the browse "
    "filter are shown in the status line of every result; a hidden option never shapes a request "
    "without being named."
)

REFERENCE_TYPES: tuple[tuple[str, str], ...] = (
    ("Hierarchical references (i=33)", "i=33"),
    ("All references (i=31)", "i=31"),
    ("Organizes (i=35)", "i=35"),
    ("HasComponent (i=47)", "i=47"),
    ("HasProperty (i=46)", "i=46"),
)


class AddressSpacePage(QWidget):
    """Tree, browse filter and inspector hand-off."""

    details_requested = Signal(str)
    export_requested = Signal(str)
    monitor_requested = Signal(str)
    condition_requested = Signal(str)
    history_requested = Signal(str)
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
        self._handles: list[TaskHandle] = []

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.start_edit = QLineEdit("i=85", self)
        self.start_edit.setPlaceholderText("Start node, e.g. i=85 or ns=2;s=Line1")
        self.browse_button = QPushButton("Browse", self)
        self.browse_button.clicked.connect(self.browse)

        self.reference_combo = QComboBox(self)
        for label, node_id in REFERENCE_TYPES:
            self.reference_combo.addItem(label, node_id)
        self.reference_combo.currentIndexChanged.connect(self._refresh_options_summary)
        self.subtypes_check = QCheckBox("Include subtypes", self)
        self.subtypes_check.setChecked(True)
        self.subtypes_check.toggled.connect(self._refresh_options_summary)
        self.max_refs_spin = QSpinBox(self)
        self.max_refs_spin.setRange(1, 100_000)
        self.max_refs_spin.setValue(DEFAULT_MAX_REFERENCES_PER_NODE)
        self.max_refs_spin.valueChanged.connect(self._refresh_options_summary)

        self.options = OptionsRow("Options", self)
        self.options.add(self.reference_combo)
        self.options.add(self.subtypes_check)
        self.options.add(QLabel("max references", self))
        self.options.add(self.max_refs_spin)
        self.options.add_stretch()

        target_row = QHBoxLayout()
        target_row.addWidget(QLabel("Start node", self))
        target_row.addWidget(self.start_edit, 1)
        target_row.addWidget(self.browse_button)
        self.export_button = QPushButton("Download & export…", self)
        self.export_button.clicked.connect(self._on_export_clicked)
        target_row.addWidget(self.export_button)
        self.monitor_button = QPushButton("Monitor…", self)
        self.monitor_button.clicked.connect(self._on_monitor_clicked)
        target_row.addWidget(self.monitor_button)
        self.condition_button = QPushButton("Condition state…", self)
        self.condition_button.clicked.connect(self._on_condition_clicked)
        target_row.addWidget(self.condition_button)
        self.history_button = QPushButton("History…", self)
        self.history_button.clicked.connect(self._on_history_clicked)
        target_row.addWidget(self.history_button)

        self.model = NodeTreeModel(self)
        self.model.browse_requested.connect(self._request_browse)
        self.view = QTreeView(self)
        self.view.setAccessibleName("Address space tree")
        self.view.setModel(self.model)
        self.view.setUniformRowHeights(True)
        self.view.setAlternatingRowColors(True)
        self.view.setHeaderHidden(True)
        install_tree_copy(self.view)
        self.view.expanded.connect(self._on_expanded)
        if self.view.selectionModel() is not None:
            self.view.selectionModel().currentChanged.connect(self._on_current_changed)

        self.status_label = QLabel("Connect a session, then browse.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addLayout(target_row)
        layout.addWidget(self.options)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.status_label)

        self._refresh_options_summary()
        bind_context(self, manager, context)

    # -- context ----------------------------------------------------------
    def set_context(self, context: SessionContext | None) -> None:
        if self._context is context:
            return
        if self._context is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                self._context.connection_changed.disconnect(self._on_connection_changed)
        self._context = context
        if context is not None:
            context.connection_changed.connect(self._on_connection_changed)
            # The page may be created after the session connected (a successful
            # connect opens this page), so seed it from the current fact.
            if context.is_connected and context.connection is not None:
                self._on_connection_changed(context.connection)
        self.browse_button.setEnabled(context is not None and context.is_connected)

    def _on_connection_changed(self, connection: ConnectionInfo | None) -> None:
        connected = connection is not None
        self.browse_button.setEnabled(connected)
        if not connected:
            self.model.clear()
            self._set_status("Disconnected. The tree is cleared; nothing was sent.")
            return
        self._set_status(f"Connected to {connection.endpoint_url}. Browse the start node to load its children.")
        self.browse()

    # -- browse -----------------------------------------------------------
    def browse(self) -> None:
        if self._context is None or not self._context.is_connected:
            self._set_status("Connect a session before browsing.")
            return
        try:
            node_id = clean_node_id(self.start_edit.text())
        except InvalidNodeIdError as exc:
            self._set_status(str(exc))
            return
        self.model.set_root(node_id)
        self._set_status(f"Reading the children of {node_id}…")
        self._request_browse(node_id)

    def _request_browse(self, node_id: str) -> None:
        if self._context is None or not self._context.is_connected:
            self._set_status("Connect a session before browsing.")
            return
        options = self._options()
        epoch = self.model.epoch
        handle = self._runner.submit(
            lambda: self._context.service.browse_children(node_id, options),
            key=f"browse:{node_id}",
            on_done=functools.partial(self._on_children, node_id, epoch, options),
            on_error=functools.partial(self._on_browse_error, node_id, epoch),
        )
        self._handles.append(handle)

    def _on_children(
        self,
        node_id: str,
        epoch: int,
        options: BrowseOptions,
        entries: list[ChildEntry],
    ) -> None:
        if not self.model.add_children(node_id, entries, epoch=epoch):
            self._set_status(f"A stale result for {node_id} was dropped; the tree has a newer root.")
            return
        self._set_status(
            f"{len(entries)} child node(s) below {node_id} with {options.describe()}."
        )

    def _on_browse_error(self, node_id: str, epoch: int, message: str) -> None:
        self.model.note_error(node_id, message, epoch=epoch)
        self._set_status(f"Browsing {node_id} failed: {message}")

    # -- selection --------------------------------------------------------
    def current_start_node(self) -> str:
        return self.start_edit.text().strip() or "i=85"

    def set_start_node(self, node_id: str) -> bool:
        """Fill the start node only; this page never browses because of it."""
        try:
            cleaned = clean_node_id(node_id)
        except InvalidNodeIdError as exc:
            self._set_status(str(exc))
            return False
        self.start_edit.setText(cleaned)
        return True

    def _on_export_clicked(self) -> None:
        node_id = self.start_edit.text().strip() or "i=85"
        self.export_requested.emit(node_id)

    def _on_monitor_clicked(self) -> None:
        selected = self._context.selected_node if self._context is not None else ""
        node_id = selected or self.start_edit.text().strip() or "i=85"
        self.monitor_requested.emit(node_id)

    def _on_condition_clicked(self) -> None:
        selected = self._context.selected_node if self._context is not None else ""
        node_id = selected or self.start_edit.text().strip() or "i=85"
        self.condition_requested.emit(node_id)

    def _on_history_clicked(self) -> None:
        selected = self._context.selected_node if self._context is not None else ""
        node_id = selected or self.start_edit.text().strip() or "i=85"
        self.history_requested.emit(node_id)

    def _on_expanded(self, index: QModelIndex) -> None:
        """QTreeView does not reliably call fetchMore itself; ask the model once."""
        if self.model.canFetchMore(index):
            self.model.fetchMore(index)

    def _on_current_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if not current.isValid():
            return
        node_id = str(current.data(NODE_ID_ROLE) or "")
        if not node_id:
            return
        if self._context is not None:
            self._context.set_selected_node(node_id)
        self.details_requested.emit(node_id)

    # -- filter -----------------------------------------------------------
    def _options(self) -> BrowseOptions:
        return BrowseOptions(
            reference_type_id=str(self.reference_combo.currentData() or DEFAULT_REFERENCE_TYPE_ID),
            include_subtypes=self.subtypes_check.isChecked(),
            direction="Forward",
            max_references_per_node=int(self.max_refs_spin.value()),
        )

    def _refresh_options_summary(self) -> None:
        parts: list[str] = []
        reference = str(self.reference_combo.currentData() or DEFAULT_REFERENCE_TYPE_ID)
        if reference != DEFAULT_REFERENCE_TYPE_ID:
            parts.append(self.reference_combo.currentText())
        if not self.subtypes_check.isChecked():
            parts.append("no subtypes")
        if int(self.max_refs_spin.value()) != DEFAULT_MAX_REFERENCES_PER_NODE:
            parts.append(f"max {self.max_refs_spin.value()}")
        if parts:
            parts.append("Forward")
        self.options.set_active(", ".join(parts))

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        for handle in self._handles:
            handle.cancel()
        self._handles.clear()


__all__ = ["AddressSpacePage", "REFERENCE_TYPES", "Qt"]
