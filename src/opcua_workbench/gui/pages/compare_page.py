"""Compare activity: load two saved snapshots, compare them, export the report.

The page compares snapshots only. Loading and comparing construct no client and
contact no server, so it works offline.
"""

from __future__ import annotations

import functools
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...compare import compare_address_spaces
from ...exporters import load_snapshot_file, write_comparison
from ...models import AddressSpace, ComparisonConfig, ComparisonResult, Difference
from ..async_runner import AsyncRunner, TaskHandle
from ..tab_notice import OptionsRow, TabNotice
from ..table_clipboard import install_table_copy

SUMMARY = "Compare two saved address-space snapshots offline and read every difference with its scope."
DETAIL = (
    "Both sides are JSON snapshots written by Download & export. The result states whether the "
    "comparison is like-for-like: different start nodes, an unread value or a partial snapshot is "
    "named as a warning, never presented as a device difference."
)

COLUMNS = ("Kind", "Node", "Attribute", "Reference", "Candidate", "Detail")


class DifferenceTableModel(QAbstractTableModel):
    """Bounded row model for comparison differences."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[Difference] = []

    def set_differences(self, rows: list[Difference]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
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
        row = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            values = (
                row.label,
                row.node_key,
                row.attribute,
                row.reference_value,
                row.candidate_value,
                row.detail,
            )
            return values[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{row.label}: {row.node_key} {row.attribute}".strip()
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section]
        return section + 1


class ComparePage(QWidget):
    """Two snapshot sides, one result table."""

    status_changed = Signal(str)

    def __init__(self, runner: AsyncRunner, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runner = runner
        self._spaces: dict[str, AddressSpace | None] = {"reference": None, "candidate": None}
        self._result: ComparisonResult | None = None
        self._pending = 0
        self._handles: list[TaskHandle] = []

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.reference_edit = QLineEdit(self)
        self.reference_edit.setReadOnly(True)
        self.reference_edit.setPlaceholderText("No reference snapshot loaded")
        self.reference_button = QPushButton("Load reference JSON…", self)
        self.reference_button.clicked.connect(lambda: self._choose("reference"))
        self.reference_label = self._side_label()

        self.candidate_edit = QLineEdit(self)
        self.candidate_edit.setReadOnly(True)
        self.candidate_edit.setPlaceholderText("No candidate snapshot loaded")
        self.candidate_button = QPushButton("Load candidate JSON…", self)
        self.candidate_button.clicked.connect(lambda: self._choose("candidate"))
        self.candidate_label = self._side_label()

        self.values_check = QCheckBox("Compare values", self)
        self.values_check.setChecked(True)
        self.descriptions_check = QCheckBox("Compare descriptions", self)
        self.references_check = QCheckBox("Compare references", self)
        self.references_check.setChecked(True)
        for check in (self.values_check, self.descriptions_check, self.references_check):
            check.toggled.connect(self._refresh_scope)

        self.options = OptionsRow("Scope", self)
        self.options.add(self.values_check)
        self.options.add(self.descriptions_check)
        self.options.add(self.references_check)
        self.options.add_stretch()

        self.compare_button = QPushButton("Compare", self)
        self.compare_button.clicked.connect(self.compare)
        self.export_button = QPushButton("Export report…", self)
        self.export_button.clicked.connect(self._export_dialog)

        actions = QHBoxLayout()
        actions.addWidget(self.compare_button)
        actions.addWidget(self.export_button)
        actions.addStretch(1)

        self.scope_label = QLabel("", self)
        self.scope_label.setObjectName("mutedLabel")
        self.scope_label.setWordWrap(True)
        self.status_label = QLabel("Load two snapshots to compare.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)
        self.warnings_label = QLabel("", self)
        self.warnings_label.setObjectName("mutedLabel")
        self.warnings_label.setWordWrap(True)

        self.model = DifferenceTableModel(self)
        self.view = QTableView(self)
        self.view.setAccessibleName("Comparison differences")
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        install_table_copy(self.view)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addWidget(self._side_row(self.reference_edit, self.reference_button))
        layout.addWidget(self.reference_label)
        layout.addWidget(self._side_row(self.candidate_edit, self.candidate_button))
        layout.addWidget(self.candidate_label)
        layout.addWidget(self.options)
        layout.addWidget(self.scope_label)
        layout.addLayout(actions)
        layout.addWidget(self.status_label)
        layout.addWidget(self.warnings_label)
        layout.addWidget(self.view, 1)

        self._refresh_scope()
        self._refresh_controls()

    # -- facts ------------------------------------------------------------
    @property
    def result(self) -> ComparisonResult | None:
        return self._result

    def space(self, side: str) -> AddressSpace | None:
        return self._spaces.get(side)

    # -- loading ----------------------------------------------------------
    def _side_label(self) -> QLabel:
        label = QLabel("Not loaded.", self)
        label.setObjectName("mutedLabel")
        label.setWordWrap(True)
        return label

    def _side_row(self, edit: QLineEdit, button: QPushButton) -> QWidget:
        row = QWidget(self)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(edit, 1)
        layout.addWidget(button)
        return row

    def _choose(self, side: str) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Load an address-space snapshot",
            "",
            "Address-space snapshots (*.json *.xml);;JSON (*.json);;NodeSet2 (*.xml)",
        )
        if path:
            self.load_side(side, path)

    def load_side(self, side: str, path: Path | str) -> TaskHandle:
        if side not in self._spaces:
            raise ValueError(f"Unknown comparison side {side!r}")
        target = Path(path)
        self._pending += 1
        self._refresh_controls()
        self._set_status(f"Reading {target.name}…")
        handle = self._runner.submit_call(
            load_snapshot_file,
            target,
            on_done=functools.partial(self._on_loaded, side, target),
            on_error=functools.partial(self._on_error, f"Reading {target.name}"),
        )
        self._handles.append(handle)
        return handle

    def _on_loaded(self, side: str, path: Path, space: AddressSpace) -> None:
        self._pending = max(0, self._pending - 1)
        self._spaces[side] = space
        edit = self.reference_edit if side == "reference" else self.candidate_edit
        label = self.reference_label if side == "reference" else self.candidate_label
        edit.setText(str(path))
        label.setText(
            f"{space.node_count} node(s), {space.edge_count} reference(s) from "
            f"{space.endpoint_url or 'an unrecorded endpoint'}; {space.summary_text()}."
        )
        self._result = None
        self.model.set_differences([])
        self.warnings_label.clear()
        self._refresh_controls()
        self._set_status(f"{side.capitalize()} snapshot loaded: {path.name}.")

    # -- comparison -------------------------------------------------------
    def compare(self) -> None:
        reference = self._spaces["reference"]
        candidate = self._spaces["candidate"]
        if reference is None or candidate is None:
            self._set_status("Load both snapshots before comparing.")
            return
        config = ComparisonConfig(
            compare_values=self.values_check.isChecked(),
            compare_descriptions=self.descriptions_check.isChecked(),
            compare_references=self.references_check.isChecked(),
        )
        self._result = None
        self.model.set_differences([])
        self.export_button.setEnabled(False)
        self._set_status(f"Comparing with {config.describe()}…")
        handle = self._runner.submit_call(
            compare_address_spaces,
            reference,
            candidate,
            config,
            on_done=self._on_compared,
            on_error=functools.partial(self._on_error, "Comparing"),
        )
        self._handles.append(handle)

    def _on_compared(self, result: ComparisonResult) -> None:
        self._result = result
        self.model.set_differences(result.differences)
        self.warnings_label.setText("\n".join(result.warnings))
        self._refresh_controls()
        self._set_status(result.summary_text())

    # -- export -----------------------------------------------------------
    def _export_dialog(self) -> None:
        if self._result is None:
            return
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export the comparison report", "comparison.json", "Comparison JSON (*.json)"
        )
        if path:
            if not path.lower().endswith(".json"):
                path += ".json"
            self.export_to(path)

    def export_to(self, path: Path | str) -> TaskHandle | None:
        if self._result is None:
            self._set_status("Run a comparison before exporting.")
            return None
        target = Path(path)
        handle = self._runner.submit_call(
            write_comparison,
            target,
            self._result,
            on_done=functools.partial(self._on_exported, target),
            on_error=functools.partial(self._on_error, "Exporting the report"),
        )
        self._handles.append(handle)
        return handle

    def _on_exported(self, target: Path, written: str) -> None:
        self._set_status(f"Wrote {written} ({target.name}).")

    # -- state ------------------------------------------------------------
    def _refresh_scope(self) -> None:
        config = ComparisonConfig(
            compare_values=self.values_check.isChecked(),
            compare_descriptions=self.descriptions_check.isChecked(),
            compare_references=self.references_check.isChecked(),
        )
        self.scope_label.setText(f"Compared facts: {config.describe()}.")
        parts = []
        if self.values_check.isChecked():
            parts.append("values")
        if self.descriptions_check.isChecked():
            parts.append("descriptions")
        if self.references_check.isChecked():
            parts.append("references")
        self.options.set_active(", ".join(parts))

    def _refresh_controls(self) -> None:
        loading = self._pending > 0
        self.reference_button.setEnabled(not loading)
        self.candidate_button.setEnabled(not loading)
        ready = all(self._spaces[side] is not None for side in self._spaces)
        self.compare_button.setEnabled(ready and not loading)
        self.export_button.setEnabled(self._result is not None and not loading)

    def _on_error(self, action: str, message: str) -> None:
        self._pending = max(0, self._pending - 1)
        self._refresh_controls()
        self._set_status(f"{action} failed: {message}")

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        for handle in self._handles:
            handle.cancel()
        self._handles.clear()
