"""Bound download and export page.

A download is a budgeted request. The page names the budget before it starts, the
progress while it runs, and every cut afterwards; the export buttons stay disabled
until a snapshot exists.
"""

from __future__ import annotations

import functools
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...defaults import (
    DEFAULT_DOWNLOAD_MAX_DEPTH,
    DEFAULT_DOWNLOAD_MAX_NODES,
    MAX_DOWNLOAD_MAX_DEPTH,
    MAX_DOWNLOAD_MAX_NODES,
)
from ...errors import InvalidNodeIdError
from ...exporters import write_address_space, write_nodeset2
from ...models import AddressSpace, DownloadProgress, TraversalConfig, clean_node_id
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import OptionsRow, TabNotice
from .binding import bind_context

SUMMARY = "Download a bounded snapshot of the address space and write it as JSON or CSV."
DETAIL = (
    "The download stops at the node budget, depth limit and reference cap you set. Values and "
    "descriptions are only read when ticked; every cut and every refused node is reported in the "
    "status line and in the exported summary."
)


class ExportPage(QWidget):
    """Download controls, progress and the two export buttons."""

    status_changed = Signal(str)
    download_finished = Signal(object)  # AddressSpace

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
        self._space: AddressSpace | None = None
        self._download_key = ""
        self._busy = False

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.start_edit = QLineEdit("i=85", self)
        self.start_edit.setPlaceholderText("Start node, e.g. i=85 or ns=2;s=Line1")

        self.max_nodes_spin = QSpinBox(self)
        self.max_nodes_spin.setRange(1, MAX_DOWNLOAD_MAX_NODES)
        self.max_nodes_spin.setValue(DEFAULT_DOWNLOAD_MAX_NODES)
        self.max_nodes_spin.setSuffix(" nodes")
        self.max_nodes_spin.valueChanged.connect(self._refresh_options_summary)

        self.max_depth_spin = QSpinBox(self)
        self.max_depth_spin.setRange(0, MAX_DOWNLOAD_MAX_DEPTH)
        self.max_depth_spin.setValue(DEFAULT_DOWNLOAD_MAX_DEPTH)
        self.max_depth_spin.setSpecialValueText("no depth limit")
        self.max_depth_spin.valueChanged.connect(self._refresh_options_summary)

        self.values_check = QCheckBox("Read values", self)
        self.values_check.toggled.connect(self._refresh_options_summary)
        self.descriptions_check = QCheckBox("Read descriptions", self)
        self.descriptions_check.toggled.connect(self._refresh_options_summary)

        self.options = OptionsRow("Download options", self)
        self.options.add(self.max_nodes_spin)
        self.options.add(self.max_depth_spin)
        self.options.add(self.values_check)
        self.options.add(self.descriptions_check)
        self.options.add_stretch()

        self.download_button = QPushButton("Download", self)
        self.download_button.clicked.connect(self.download)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        self.export_json_button = QPushButton("Export JSON…", self)
        self.export_json_button.clicked.connect(lambda: self._export_dialog(".json"))
        self.export_csv_button = QPushButton("Export CSV…", self)
        self.export_csv_button.clicked.connect(lambda: self._export_dialog(".csv"))
        self.export_nodeset_button = QPushButton("Export NodeSet2…", self)
        self.export_nodeset_button.clicked.connect(lambda: self._export_dialog(".xml"))

        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("Start node", self))
        top_row.addWidget(self.start_edit, 1)
        top_row.addWidget(self.download_button)
        top_row.addWidget(self.cancel_button)

        export_row = QHBoxLayout()
        export_row.addWidget(self.export_json_button)
        export_row.addWidget(self.export_csv_button)
        export_row.addWidget(self.export_nodeset_button)
        export_row.addStretch(1)

        self.progress_label = QLabel("", self)
        self.progress_label.setObjectName("mutedLabel")
        self.progress_label.setWordWrap(True)
        self.status_label = QLabel("Connect a session, then download.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)
        self.coverage_label = QLabel("", self)
        self.coverage_label.setObjectName("mutedLabel")
        self.coverage_label.setWordWrap(True)
        self.coverage_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addLayout(top_row)
        layout.addWidget(self.options)
        layout.addLayout(export_row)
        layout.addWidget(self.progress_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.coverage_label)
        layout.addStretch(1)

        self._runner.cancelled.connect(self._on_cancelled)
        bind_context(self, manager, context)
        self._refresh_options_summary()
        self._refresh_controls()

    # -- facts ------------------------------------------------------------
    @property
    def space(self) -> AddressSpace | None:
        return self._space

    def set_context(self, context: SessionContext | None) -> None:
        self._refresh_controls()
        if context is None:
            self._set_status("No session. Connect one in Sessions first.")
        elif not context.is_connected:
            self._set_status("Connect a session before downloading.")

    def set_start_node(self, node_id: str) -> None:
        cleaned = str(node_id or "").strip()
        if cleaned:
            self.start_edit.setText(cleaned)

    # -- download ---------------------------------------------------------
    def download(self) -> None:
        context = self._manager.active
        if context is None or not context.is_connected:
            self._set_status("Connect a session before downloading.")
            return
        try:
            node_id = clean_node_id(self.start_edit.text())
        except InvalidNodeIdError as exc:
            self._set_status(str(exc))
            return
        config = TraversalConfig(
            start_node_ids=[node_id],
            max_nodes=int(self.max_nodes_spin.value()),
            max_depth=int(self.max_depth_spin.value()),
            include_values=self.values_check.isChecked(),
            include_description=self.descriptions_check.isChecked(),
        )
        key = f"download:{context.session_id}"
        self._download_key = key
        self._space = None
        self._busy = True
        self._refresh_controls()
        self.progress_label.setText("")
        self.coverage_label.clear()
        self._set_status(f"Downloading from {node_id}: {config.normalised().describe()}…")
        progress = self._runner.progress_callback(key)
        self._runner.submit(
            lambda: context.service.download(config, progress=progress),
            key=key,
            on_done=self._on_downloaded,
            on_error=self._on_error,
            on_progress=self._on_progress,
        )

    def cancel(self) -> None:
        if self._download_key:
            self._runner.cancel(self._download_key)
            self._set_status("Cancelling the download…")

    def _on_downloaded(self, space: AddressSpace) -> None:
        self._busy = False
        self._space = space
        self.progress_label.setText("")
        self.coverage_label.setText(space.coverage_text())
        self._set_status(space.summary_text())
        self._refresh_controls()
        self.download_finished.emit(space)

    def _on_progress(self, progress: DownloadProgress) -> None:
        self.progress_label.setText(progress.message)

    def _on_error(self, message: str) -> None:
        self._busy = False
        self._refresh_controls()
        self._set_status(message)

    def _on_cancelled(self, key: str) -> None:
        if key != self._download_key:
            return
        self._busy = False
        self._space = None
        self.progress_label.setText("")
        self.coverage_label.clear()
        self._refresh_controls()
        self._set_status("Download cancelled; the partial snapshot was discarded.")

    # -- export -----------------------------------------------------------
    def export_to(self, path: Path | str) -> TaskHandle | None:
        if self._space is None:
            self._set_status("Run a download before exporting.")
            return None
        target = Path(path)
        writer = write_nodeset2 if target.suffix.lower() == ".xml" else write_address_space
        return self._runner.submit_call(
            writer,
            target,
            self._space,
            on_done=functools.partial(self._on_exported, target),
            on_error=self._on_error,
        )

    def _on_exported(self, target: Path, written: str) -> None:
        self._set_status(f"Wrote {written} ({target.name}).")

    def _export_dialog(self, suffix: str) -> None:
        if self._space is None:
            return
        label = {".json": "JSON", ".xml": "NodeSet2 XML"}.get(suffix, "CSV")
        path, _selected = QFileDialog.getSaveFileName(
            self, f"Export the address space as {label}", f"address-space{suffix}", f"{label} (*{suffix})"
        )
        if path:
            if not path.lower().endswith(suffix):
                path += suffix
            self.export_to(path)

    # -- state ------------------------------------------------------------
    def _refresh_options_summary(self) -> None:
        parts: list[str] = []
        if int(self.max_nodes_spin.value()) != DEFAULT_DOWNLOAD_MAX_NODES:
            parts.append(f"max {self.max_nodes_spin.value()} nodes")
        if int(self.max_depth_spin.value()) != DEFAULT_DOWNLOAD_MAX_DEPTH:
            parts.append(f"depth {self.max_depth_spin.value()}")
        if self.values_check.isChecked():
            parts.append("values")
        if self.descriptions_check.isChecked():
            parts.append("descriptions")
        self.options.set_active(", ".join(parts))

    def _refresh_controls(self) -> None:
        context = self._manager.active
        connected = context is not None and context.is_connected
        self.download_button.setEnabled(connected and not self._busy)
        self.cancel_button.setEnabled(self._busy)
        can_export = self._space is not None and not self._busy
        self.export_json_button.setEnabled(can_export)
        self.export_csv_button.setEnabled(can_export)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self._busy and self._download_key:
            self._runner.cancel(self._download_key)
        self._busy = False
