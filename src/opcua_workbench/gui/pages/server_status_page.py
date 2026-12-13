"""Server status page: one read, every field with its status."""

from __future__ import annotations

import functools
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...exporters import write_server_status
from ...models import ServerStatusSnapshot, isoformat
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from ..table_clipboard import install_table_copy
from .binding import bind_context

SUMMARY = "Read ServerStatus, BuildInfo and OperationLimits once, and export the observation."
DETAIL = (
    "Every field is one read with its own status. A standard node the server answers with a Null "
    "value is shown as 'not stated', never as zero or false; the exported document keeps that list."
)


class ServerStatusPage(QWidget):
    """Read-only diagnostics surface."""

    status_changed = Signal(str)
    snapshot_changed = Signal(object)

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
        self._snapshot: ServerStatusSnapshot | None = None
        self._handle: TaskHandle | None = None

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.refresh_button = QPushButton("Refresh", self)
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button = QPushButton("Export snapshot…", self)
        self.export_button.clicked.connect(self._export_dialog)

        buttons = QHBoxLayout()
        buttons.addWidget(self.refresh_button)
        buttons.addWidget(self.export_button)
        buttons.addStretch(1)

        self.state_label = self._value_label()
        self.current_time_label = self._value_label()
        self.start_time_label = self._value_label()
        self.service_level_label = self._value_label()
        self.auditing_label = self._value_label()
        self.shutdown_label = self._value_label()
        self.build_label = self._value_label()
        self.arrays_label = self._value_label()
        self.read_at_label = self._value_label()

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.addRow("State", self.state_label)
        form.addRow("Current time", self.current_time_label)
        form.addRow("Start time", self.start_time_label)
        form.addRow("Service level", self.service_level_label)
        form.addRow("Auditing", self.auditing_label)
        form.addRow("Shutdown", self.shutdown_label)
        form.addRow("Build", self.build_label)
        form.addRow("Arrays", self.arrays_label)
        form.addRow("Read at", self.read_at_label)

        self.limits = QTableWidget(0, 3, self)
        self.limits.setHorizontalHeaderLabels(["Operation limit", "Value", "Status"])
        self.limits.verticalHeader().setVisible(False)
        self.limits.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.limits.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.limits.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.limits.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.limits.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        install_table_copy(self.limits)

        self.notes_label = QLabel("", self)
        self.notes_label.setObjectName("mutedLabel")
        self.notes_label.setWordWrap(True)
        self.status_label = QLabel("Connect a session, then refresh.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addLayout(buttons)
        layout.addLayout(form)
        layout.addWidget(QLabel("Operation limits", self))
        layout.addWidget(self.limits, 1)
        layout.addWidget(self.notes_label)
        layout.addWidget(self.status_label)

        bind_context(self, manager, context)
        self._refresh_controls()

    # -- facts ------------------------------------------------------------
    @property
    def snapshot(self) -> ServerStatusSnapshot | None:
        return self._snapshot

    def _value_label(self) -> QLabel:
        label = QLabel("—", self)
        label.setObjectName("mutedLabel")
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setWordWrap(True)
        return label

    def set_context(self, context: SessionContext | None) -> None:
        self._refresh_controls()
        if context is None or not context.is_connected:
            self._set_status("Connect a session, then refresh.")

    # -- reading ----------------------------------------------------------
    def refresh(self) -> TaskHandle | None:
        context = self._manager.active
        if context is None or not context.is_connected:
            self._set_status("Connect a session before reading the server status.")
            return None
        if self._handle is not None and self._handle.is_active:
            self._handle.cancel()
        self._set_status("Reading ServerStatus…")
        self._handle = self._runner.submit(
            context.service.read_server_status,
            key=f"server-status:{context.session_id}",
            on_done=self._on_snapshot,
            on_error=self._on_error,
        )
        self._refresh_controls()
        return self._handle

    def _on_snapshot(self, snapshot: ServerStatusSnapshot) -> None:
        self._snapshot = snapshot
        self.state_label.setText(
            snapshot.state
            if snapshot.state_status == "Good"
            else f"{snapshot.state} (read returned {snapshot.state_status})"
        )
        self.current_time_label.setText(isoformat(snapshot.current_time) or "not stated")
        self.start_time_label.setText(isoformat(snapshot.start_time) or "not stated")
        self.service_level_label.setText(
            "not stated" if snapshot.service_level is None else str(snapshot.service_level)
        )
        self.auditing_label.setText(
            "not stated" if snapshot.auditing is None else ("yes" if snapshot.auditing else "no")
        )
        if snapshot.seconds_till_shutdown is None and not snapshot.shutdown_reason:
            self.shutdown_label.setText("not stated")
        else:
            seconds = "?" if snapshot.seconds_till_shutdown is None else str(snapshot.seconds_till_shutdown)
            reason = snapshot.shutdown_reason or "(no reason stated)"
            self.shutdown_label.setText(f"in {seconds} s · {reason}")
        self.build_label.setText(snapshot.build_info.label() or "not stated")
        self.arrays_label.setText(
            f"{snapshot.namespace_count} namespace(s), {snapshot.server_array_count} server URI(s)"
        )
        self.read_at_label.setText(isoformat(snapshot.read_at) or "")

        self.limits.setRowCount(len(snapshot.operation_limits))
        for row, limit in enumerate(snapshot.operation_limits):
            self.limits.setItem(row, 0, QTableWidgetItem(limit.name))
            self.limits.setItem(row, 1, QTableWidgetItem(limit.text()))
            self.limits.setItem(row, 2, QTableWidgetItem(limit.status))
        self.notes_label.setText(
            "\n".join(f"{name}: {reason}" for name, reason in sorted(snapshot.unavailable.items()))
        )
        self._refresh_controls()
        self._set_status(snapshot.summary_text())
        self.snapshot_changed.emit(snapshot)

    def _on_error(self, message: str) -> None:
        self._refresh_controls()
        self._set_status(f"Reading the server status failed: {message}")

    # -- export -----------------------------------------------------------
    def _export_dialog(self) -> None:
        if self._snapshot is None:
            return
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export the server status", "server-status.json", "Server status JSON (*.json)"
        )
        if path:
            if not path.lower().endswith(".json"):
                path += ".json"
            self.export_to(path)

    def export_to(self, path: Path | str) -> TaskHandle | None:
        if self._snapshot is None:
            self._set_status("Refresh before exporting.")
            return None
        target = Path(path)
        return self._runner.submit_call(
            write_server_status,
            target,
            self._snapshot,
            on_done=functools.partial(self._on_exported, target),
            on_error=self._on_error,
        )

    def _on_exported(self, target: Path, written: str) -> None:
        self._set_status(f"Wrote {written} ({target.name}).")

    # -- state ------------------------------------------------------------
    def _refresh_controls(self) -> None:
        context = self._manager.active
        connected = context is not None and context.is_connected
        busy = self._handle is not None and self._handle.is_active
        self.refresh_button.setEnabled(connected and not busy)
        self.export_button.setEnabled(self._snapshot is not None and not busy)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self._handle is not None and self._handle.is_active:
            self._handle.cancel()


__all__ = ["ServerStatusPage"]
