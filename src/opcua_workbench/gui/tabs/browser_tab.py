"""The Address space page: a lazily browsed tree over the current session.

Rules this page keeps:

* One row per target NodeId; children are browsed only when a row is expanded
  or the start node is (re)loaded — the page never downloads the whole tree.
* A cleared tree deletes its items, so a late browse result must be dropped
  (``_tree_generation``) instead of touching deleted widgets; a dropped result
  must not clear the loading marker of the newer browse.
* Selecting a row emits ``selection_changed``; other pages read the selection
  only through the window's provider, never through this widget's internals.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...models import ChildEntry
from ..async_runner import AsyncRunner
from .base import WorkbenchPage

_logger = logging.getLogger(__name__)

ITEM_LOADED = Qt.UserRole + 1
ITEM_NODE_ID = Qt.UserRole + 2


class BrowserPage(WorkbenchPage):
    """Lazy address-space tree of the connected session."""

    #: Emitted with the NodeId when the selected row changes (empty = none).
    selection_changed = Signal(str)

    def __init__(self, runner: AsyncRunner, service, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runner = runner
        self._service = service
        self._connected = False
        self._tree_generation = 0
        self._loading: set[str] = set()
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        header = QHBoxLayout()
        title = QLabel("Address space")
        title.setObjectName("sectionTitle")
        header.addWidget(title)
        header.addStretch(1)
        layout.addLayout(header)

        note = QLabel(
            "Children are read when a row is expanded. The tree shows what this session has "
            "actually browsed — unloaded branches are not searched."
        )
        note.setObjectName("subTitle")
        note.setWordWrap(True)
        layout.addWidget(note)

        controls = QHBoxLayout()
        self.start_edit = QLineEdit("i=85")
        self.start_edit.setPlaceholderText("Start NodeId, e.g. i=85 or ns=2;s=Plant")
        self.start_edit.returnPressed.connect(self._on_load)
        self.load_btn = QPushButton("Load")
        self.load_btn.setObjectName("primary")
        self.load_btn.clicked.connect(self._on_load)
        self.refresh_btn = QPushButton("Reload")
        self.refresh_btn.clicked.connect(self._on_load)
        controls.addWidget(QLabel("Start node"))
        controls.addWidget(self.start_edit, 1)
        controls.addWidget(self.load_btn)
        controls.addWidget(self.refresh_btn)
        layout.addLayout(controls)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Browse name", "Node class", "NodeId"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.tree.itemExpanded.connect(self._on_item_expanded)
        self.tree.currentItemChanged.connect(self._on_current_changed)
        layout.addWidget(self.tree, 1)

        self.status_label = QLabel("Not connected.")
        self.status_label.setObjectName("hintLabel")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

    # -- state -------------------------------------------------------------
    def set_connected(self, connected: bool, connection: Any = None) -> None:
        self._connected = connected
        self._tree_generation += 1
        self._loading.clear()
        self.tree.clear()
        if connected:
            self._set_status("Connected. Load a start node to browse.")
            self._on_load()
        else:
            self._set_status("Not connected.")

    # -- actions -----------------------------------------------------------
    def _on_load(self) -> None:
        if not self._connected:
            self._set_status("Connect first.", error=True)
            return
        node_id = self.start_edit.text().strip() or "i=85"
        self._tree_generation += 1
        generation = self._tree_generation
        self._loading.clear()
        self.tree.clear()
        root = QTreeWidgetItem([node_id, "", node_id])
        root.setData(0, ITEM_NODE_ID, node_id)
        self.tree.addTopLevelItem(root)
        self._load_children(root, node_id, generation, root_item=True)

    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        if item.data(0, ITEM_LOADED):
            return
        node_id = item.data(0, ITEM_NODE_ID)
        self._load_children(item, node_id, self._tree_generation)

    def _load_children(
        self, item: QTreeWidgetItem, node_id: str, generation: int, *, root_item: bool = False
    ) -> None:
        if node_id in self._loading:
            return
        self._loading.add(node_id)
        if root_item:
            self._set_status(f"Browsing children of {node_id}…")

        def on_done(children: list[ChildEntry]) -> None:
            stale = generation != self._tree_generation
            if node_id in self._loading:
                self._loading.discard(node_id)
            if stale or self._closed:
                return  # a newer browse owns the tree now; its marker stays untouched
            item.takeChildren()
            for child in children:
                row = QTreeWidgetItem([child.browse_name or child.display_name, child.node_class, child.node_id])
                row.setData(0, ITEM_NODE_ID, child.node_id)
                if child.node_class in ("Object", "Folder", "Variable", "Method", "ObjectType", "VariableType"):
                    # Unknown whether it has children: a dummy child makes it expandable.
                    placeholder = QTreeWidgetItem(["…", "", ""])
                    row.addChild(placeholder)
                item.addChild(row)
            item.setData(0, ITEM_LOADED, True)
            if root_item:
                self._set_status(f"{len(children)} child node(s) of {node_id}.")
                self.tree.expandItem(item)

        def on_error(message: str) -> None:
            stale = generation != self._tree_generation
            self._loading.discard(node_id)
            if stale or self._closed:
                return
            self._set_status(f"Browse of {node_id} failed: {message}", error=True)

        self._submit(lambda: self._service.browse_children(node_id), on_done=on_done, on_error=on_error)

    # -- selection ---------------------------------------------------------
    def _on_current_changed(self, current: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None) -> None:
        if current is None or self._closed:
            self.selection_changed.emit("")
            return
        node_id = current.data(0, ITEM_NODE_ID) or ""
        self.selection_changed.emit(str(node_id))

    def selected_node_id(self) -> str:
        """The NodeId of the current row (empty when nothing is selected)."""
        current = self.tree.currentItem()
        if current is None:
            return ""
        return str(current.data(0, ITEM_NODE_ID) or "")
