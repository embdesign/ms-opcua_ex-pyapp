"""The Inspector dock: attributes and value of one node.

The dock is a *view of the current selection*: it reads only when the operator
presses Inspect (or the window asks it to inspect the browser selection). It
never browses on its own and never polls.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDockWidget,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...models import NodeDetails, ValueSnapshot
from ..async_runner import AsyncRunner
from .base import TabRuntime

_logger = logging.getLogger(__name__)


class InspectorPanel(TabRuntime, QWidget):
    """Attribute table + value view for one NodeId."""

    def __init__(self, runner: AsyncRunner, service, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runner = runner
        self._service = service
        self._connected = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        target = QHBoxLayout()
        target.addWidget(QLabel("Node"))
        self.node_edit = QLineEdit()
        self.node_edit.setPlaceholderText("ns=2;s=Temperature")
        self.node_edit.returnPressed.connect(self._on_inspect)
        target.addWidget(self.node_edit, 1)
        self.inspect_btn = QPushButton("Inspect")
        self.inspect_btn.setObjectName("primary")
        self.inspect_btn.clicked.connect(self._on_inspect)
        target.addWidget(self.inspect_btn)
        self.read_btn = QPushButton("Read value")
        self.read_btn.clicked.connect(self._on_read_value)
        target.addWidget(self.read_btn)
        layout.addLayout(target)

        self.status_label = QLabel("Select a node and press Inspect.")
        self.status_label.setObjectName("hintLabel")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        attributes = QGroupBox("Attributes")
        attribute_layout = QVBoxLayout(attributes)
        self.attribute_table = QTableWidget(0, 2)
        self.attribute_table.setHorizontalHeaderLabels(["Attribute", "Value"])
        self.attribute_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.attribute_table.verticalHeader().setVisible(False)
        self.attribute_table.setEditTriggers(QTableWidget.NoEditTriggers)
        attribute_layout.addWidget(self.attribute_table)
        layout.addWidget(attributes, 2)

        value = QGroupBox("Value")
        value_layout = QVBoxLayout(value)
        self.value_view = QTextEdit()
        self.value_view.setObjectName("summary")
        self.value_view.setReadOnly(True)
        self.value_view.setPlaceholderText("No value read yet.")
        value_layout.addWidget(self.value_view)
        layout.addWidget(value, 1)

    # -- state -------------------------------------------------------------
    def set_service(self, service: Any) -> None:
        """Point the dock at another session's service (the window calls this when
        the active session changes). A read already in flight keeps its own client."""
        self._service = service

    def set_connected(self, connected: bool, connection: Any = None) -> None:
        self._connected = connected
        if not connected:
            self.attribute_table.setRowCount(0)
            self.value_view.clear()
            self._set_status("Not connected.")

    def set_target(self, node_id: str) -> None:
        """Fill the target field from the browser selection (never reads by itself)."""
        if node_id:
            self.node_edit.setText(node_id)

    # -- actions -----------------------------------------------------------
    def _on_inspect(self) -> None:
        node_id = self.node_edit.text().strip()
        if not node_id:
            self._set_status("Enter a NodeId first.", error=True)
            return
        if not self._connected:
            self._set_status("Connect first.", error=True)
            return
        self._set_status(f"Reading attributes of {node_id}…")
        self._submit(
            lambda: self._service.read_node_details(node_id),
            on_done=self._on_details,
            on_error=lambda message: self._set_status(f"Inspect failed: {message}", error=True),
        )

    def _on_details(self, details: NodeDetails) -> None:
        rows = [
            (attribute.attribute, attribute.display or str(attribute.value))
            for attribute in details.attributes
        ]
        self.attribute_table.setRowCount(len(rows))
        for row, (name, value) in enumerate(rows):
            self.attribute_table.setItem(row, 0, QTableWidgetItem(name))
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            self.attribute_table.setItem(row, 1, item)
        record = details.record
        self._set_status(
            f"{record.node_class} {record.node_id} · {len(rows)} attribute(s), "
            f"{len(details.references)} reference(s)."
        )

    def _on_read_value(self) -> None:
        node_id = self.node_edit.text().strip()
        if not node_id:
            self._set_status("Enter a NodeId first.", error=True)
            return
        if not self._connected:
            self._set_status("Connect first.", error=True)
            return
        self._set_status(f"Reading the value of {node_id}…")
        self._submit(
            lambda: self._service.read_value(node_id),
            on_done=self._on_value,
            on_error=lambda message: self._set_status(f"Value read failed: {message}", error=True),
        )

    def _on_value(self, snapshot: ValueSnapshot) -> None:
        if snapshot.encoding == "json":
            body = json.dumps(snapshot.value, indent=2, ensure_ascii=False, default=str)
        else:
            body = repr(snapshot.value)
        lines = [
            f"status: {snapshot.status}",
            f"variant type: {snapshot.variant_type or '—'}",
            f"encoding: {snapshot.encoding}",
            f"source timestamp: {snapshot.source_timestamp or '—'}",
            f"server timestamp: {snapshot.server_timestamp or '—'}",
            "",
            body,
        ]
        if snapshot.unsupported:
            lines += ["", f"unsupported parts: {len(snapshot.unsupported)}"]
        self.value_view.setPlainText("\n".join(lines))
        self._set_status(f"Value read: {snapshot.status}.")


class InspectorDock(QDockWidget):
    """Dock wrapper so the window can move/close it without owning its widgets."""

    def __init__(self, runner: AsyncRunner, service, parent: QWidget | None = None) -> None:
        super().__init__("Inspector", parent)
        self.setObjectName("inspectorDock")
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.panel = InspectorPanel(runner, service, self)
        self.setWidget(self.panel)

    def set_service(self, service: Any) -> None:
        """Follow the active session (see :meth:`InspectorPanel.set_service`)."""
        self.panel.set_service(service)

    def shutdown(self) -> None:
        self.panel.shutdown()
