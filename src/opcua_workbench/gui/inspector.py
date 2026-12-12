"""Inspector dock: attributes, value and the honest status of each fact."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..models import NodeDetails, isoformat
from .table_clipboard import install_table_copy
from .theme import monospace_font


class InspectorPanel(QWidget):
    """Shows one node; never fetches by itself."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("inspectorPanel")

        self.title_label = QLabel("No node selected", self)
        self.title_label.setObjectName("accentLabel")
        self.title_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status_label = QLabel("", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        self.attributes = QTableWidget(0, 3, self)
        self.attributes.setAccessibleName("Node attributes")
        self.attributes.setHorizontalHeaderLabels(["Attribute", "Value", "Status"])
        self.attributes.verticalHeader().setVisible(False)
        self.attributes.setAlternatingRowColors(True)
        self.attributes.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.attributes.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.attributes.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.attributes.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.attributes.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        install_table_copy(self.attributes)

        self.value_label = QLabel("Value", self)
        self.value_label.setObjectName("mutedLabel")
        self.value_view = QPlainTextEdit(self)
        self.value_view.setReadOnly(True)
        self.value_view.setFont(monospace_font())
        self.value_view.setPlaceholderText("No value read yet.")

        self.notes_label = QLabel("", self)
        self.notes_label.setObjectName("mutedLabel")
        self.notes_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(self.title_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.attributes, 3)
        layout.addWidget(self.value_label)
        layout.addWidget(self.value_view, 2)
        layout.addWidget(self.notes_label)

    # -- states -----------------------------------------------------------
    def show_placeholder(self, text: str) -> None:
        self.title_label.setText("No node selected")
        self.status_label.setText(text)
        self.attributes.setRowCount(0)
        self.value_view.clear()
        self.notes_label.clear()

    def show_loading(self, node_id: str) -> None:
        self.title_label.setText(node_id)
        self.status_label.setText("Reading attributes…")
        self.notes_label.clear()

    def show_error(self, node_id: str, message: str) -> None:
        self.title_label.setText(node_id or "Node")
        self.status_label.setText(message)
        self.status_label.setObjectName("errorLabel")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self.attributes.setRowCount(0)
        self.value_view.clear()

    def show_details(self, details: NodeDetails) -> None:
        self.status_label.setObjectName("mutedLabel")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        name = details.display_name or details.browse_name or details.node_id
        self.title_label.setText(name)
        self.status_label.setText(
            f"{details.node_id} · {details.node_class} · read status {details.status}"
        )

        rows = details.attribute_rows()
        self.attributes.setRowCount(len(rows))
        for row, attribute in enumerate(rows):
            self.attributes.setItem(row, 0, QTableWidgetItem(attribute.name))
            self.attributes.setItem(row, 1, QTableWidgetItem(attribute.value))
            status = QTableWidgetItem("" if attribute.available else attribute.status)
            if not attribute.available:
                status.setToolTip(f"{attribute.name} could not be read: {attribute.status}")
            self.attributes.setItem(row, 2, status)

        self.value_view.setPlainText(details.value_text or "No value returned for this node.")
        times = []
        if details.source_timestamp is not None:
            times.append(f"source {isoformat(details.source_timestamp)}")
        if details.server_timestamp is not None:
            times.append(f"server {isoformat(details.server_timestamp)}")
        notes = list(details.notes)
        if times:
            notes.insert(0, "Timestamps: " + ", ".join(times))
        self.notes_label.setText("\n".join(notes))
