"""Checks page: the read-only functional checks of the connected session.

The page runs the checks once per press, shows each outcome with its evidence and
exports the run as a versioned JSON or HTML report. Nothing is written, nothing is
retried, and a skipped check says why it was skipped.
"""

from __future__ import annotations

import contextlib

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...models import CheckResult, CheckRun
from ...reporting import report_html, report_json
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from ..table_clipboard import install_table_copy
from .binding import bind_context

SUMMARY = "Run the read-only functional checks against the connected server."
DETAIL = (
    "Every check reads one server fact once. A refused read is failed with its StatusCode, a "
    "missing prerequisite is skipped with its reason, and nothing is written, retried or inferred. "
    "The run can be exported as a versioned JSON or HTML report."
)

COLUMNS = ("Check", "Title", "Status", "Detail", "ms")


class CheckTableModel(QAbstractTableModel):
    """The results of the last run, in the order the checks ran."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[CheckResult] = []

    def set_results(self, results: tuple[CheckResult, ...]) -> None:
        self.beginResetModel()
        self._rows = list(results)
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
        result = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            values = (
                result.check_id,
                result.title,
                result.status,
                result.detail,
                str(result.duration_ms),
            )
            return values[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return result.label()
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return COLUMNS[section] if orientation == Qt.Orientation.Horizontal else section + 1

    def results(self) -> list[CheckResult]:
        return list(self._rows)


class ChecksPage(QWidget):
    """Run button, result table and the two report exports."""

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
        self._run: CheckRun | None = None
        self._handle: TaskHandle | None = None

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.run_button = QPushButton("Run checks", self)
        self.run_button.clicked.connect(self.run)
        self.export_json_button = QPushButton("Export JSON…", self)
        self.export_json_button.clicked.connect(self._on_export_json)
        self.export_json_button.setEnabled(False)
        self.export_html_button = QPushButton("Export HTML…", self)
        self.export_html_button.clicked.connect(self._on_export_html)
        self.export_html_button.setEnabled(False)

        actions = QHBoxLayout()
        actions.addWidget(self.run_button)
        actions.addWidget(self.export_json_button)
        actions.addWidget(self.export_html_button)
        actions.addStretch(1)

        self.model = CheckTableModel(self)
        self.view = QTableView(self)
        self.view.setAccessibleName("Functional checks")
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        install_table_copy(self.view)

        self.summary_label = QLabel("", self)
        self.summary_label.setObjectName("mutedLabel")
        self.summary_label.setWordWrap(True)
        self.status_label = QLabel("Connect a session, then Run checks.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addLayout(actions)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.status_label)

        bind_context(self, manager, context)

    # -- facts ------------------------------------------------------------
    @property
    def run_result(self) -> CheckRun | None:
        return self._run

    def results(self) -> list[CheckResult]:
        return self.model.results()

    def set_context(self, context: SessionContext | None) -> None:
        if self._context is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                self._context.connection_changed.disconnect(self._on_connection_changed)
        self._context = context
        if context is not None:
            context.connection_changed.connect(self._on_connection_changed)
        self._refresh_controls()
        if context is None or not context.is_connected:
            self._set_status("Connect a session, then Run checks.")

    def _on_connection_changed(self, _connection: object | None) -> None:
        self._refresh_controls()

    # -- run --------------------------------------------------------------
    def run(self) -> TaskHandle | None:
        context = self._manager.active
        if context is None:
            self._set_status("Connect a session before running the checks.")
            return None
        self._set_status("Running the read-only checks…")
        self._handle = self._runner.submit(
            context.service.run_checks,
            on_done=self._on_ran,
            on_error=self._on_error,
        )
        self._refresh_controls()
        return self._handle

    def _on_ran(self, run: CheckRun) -> None:
        self._run = run
        self.model.set_results(run.results)
        self.summary_label.setText(run.summary())
        self.export_json_button.setEnabled(bool(run.results))
        self.export_html_button.setEnabled(bool(run.results))
        self._set_status(
            f"Checks finished: {run.passed()} passed, {run.failed()} failed, {run.skipped()} skipped."
        )

    def _on_error(self, message: str) -> None:
        self._set_status(f"Running the checks failed: {message}")
        self._refresh_controls()

    # -- export -----------------------------------------------------------
    def _on_export_json(self) -> None:
        self._export("JSON report (*.json)", report_json, ".json")

    def _on_export_html(self) -> None:
        self._export("HTML report (*.html)", report_html, ".html")

    def _export(self, filters: str, writer, suffix: str) -> None:
        run = self._run
        if run is None:
            return
        path, _selected = QFileDialog.getSaveFileName(self, "Export report", f"check-report{suffix}", filters)
        if not path:
            return
        text = writer(run)
        self._runner.submit_call(
            _write_text,
            path,
            text,
            on_done=lambda written: self._set_status(f"Wrote {written}."),
            on_error=self._on_error,
        )

    # -- state ------------------------------------------------------------
    def _refresh_controls(self) -> None:
        context = self._manager.active
        connected = context is not None and context.is_connected
        self.run_button.setEnabled(connected)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self._handle is not None and self._handle.is_active:
            self._handle.cancel()


def _write_text(path: str, text: str) -> str:
    """Write one report file and return the path (runs on the worker executor)."""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


__all__ = ["CheckTableModel", "ChecksPage"]
