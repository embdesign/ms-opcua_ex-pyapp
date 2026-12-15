"""Sequences: load a sequence document, dry-run it, and run it once.

A dry run is pure and always available: it sends nothing and needs no session. A
real run goes through ``WorkbenchService.run_sequence``, which sends every write
and call through the one write path with a named authority, takes the gate and
releases it in a ``finally``. Like every guarded surface it stays behind the
default-off guarded-operations master enable and asks for its own confirmation.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ... import operator_text
from ...config import AppSettings
from ...errors import SequenceError
from ...models import WriteAuthority
from ...opcua.sequence_runner import SequenceRun
from ...sequence_document import SequenceDocument, load_sequence
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from .binding import bind_context

SUMMARY = "Load a sequence document, dry-run it, then run it once against this session."
DETAIL = (
    "A dry run describes every precondition, gate call and step and sends nothing. A real run is "
    "behind the guarded-operations master enable and its own confirmation; it sends each write and "
    "call once, releases the gate in a finally block and never retries or rolls back."
)


def ask_confirmation(parent: QWidget, title: str, text: str) -> bool:
    """The one confirmation dialog of this page (module-level so a test can stub it)."""
    from PySide6.QtWidgets import QMessageBox

    answer = QMessageBox.question(
        parent,
        title,
        text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


class SequencePage(QWidget):
    """Load, dry-run and confirmed run of one sequence document per session."""

    status_changed = Signal(str)

    def __init__(
        self,
        runner: AsyncRunner,
        manager: SessionManager,
        settings: AppSettings,
        parent: QWidget | None = None,
        *,
        context: SessionContext | None = None,
        tap_provider=None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._manager = manager
        self._settings = settings
        self._context: SessionContext | None = None
        self._document: SequenceDocument | None = None
        self._run: SequenceRun | None = None
        self._running = False
        self._load_handle: TaskHandle | None = None
        self._run_handle: TaskHandle | None = None
        self._run_key = ""
        self._tap_provider = tap_provider

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.guard_label = QLabel(operator_text.sequence_guarded_disabled_text(), self)
        self.guard_label.setObjectName("mutedLabel")
        self.guard_label.setWordWrap(True)

        self.path_edit = QLineEdit(self)
        self.path_edit.setPlaceholderText("Path to an opcua-workbench-sequence JSON document")
        self.browse_button = QPushButton("Choose…", self)
        self.browse_button.clicked.connect(self.choose_file)
        self.load_button = QPushButton("Load", self)
        self.load_button.clicked.connect(self.load)
        self.dry_run_button = QPushButton("Dry run", self)
        self.dry_run_button.clicked.connect(self.dry_run)

        file_row = QHBoxLayout()
        file_row.addWidget(QLabel("Document", self))
        file_row.addWidget(self.path_edit, 1)
        file_row.addWidget(self.browse_button)
        file_row.addWidget(self.load_button)
        file_row.addWidget(self.dry_run_button)

        self.document_label = QLabel("No sequence loaded.", self)
        self.document_label.setObjectName("mutedLabel")
        self.document_label.setWordWrap(True)

        self.inputs_box = QGroupBox("Inputs", self)
        self.inputs_layout = QFormLayout(self.inputs_box)
        self.input_edits: dict[str, QLineEdit] = {}
        self.inputs_box.setVisible(False)

        self.plan_view = QPlainTextEdit(self)
        self.plan_view.setReadOnly(True)
        self.plan_view.setPlaceholderText(
            "Load a sequence and press Dry run to see what it would do."
        )
        self.plan_view.setMinimumHeight(110)

        self.run_button = QPushButton("Run once…", self)
        self.run_button.clicked.connect(self.run)
        self.cancel_button = QPushButton("Cancel run", self)
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)

        run_row = QHBoxLayout()
        run_row.addWidget(self.run_button)
        run_row.addWidget(self.cancel_button)
        run_row.addStretch(1)

        self.result_view = QPlainTextEdit(self)
        self.result_view.setReadOnly(True)
        self.result_view.setPlaceholderText("Each step's outcome and the gate result appear here.")
        self.result_view.setMinimumHeight(110)

        self.status_label = QLabel("Load a sequence document to begin.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addWidget(self.guard_label)
        layout.addLayout(file_row)
        layout.addWidget(self.document_label)
        layout.addWidget(self.inputs_box)
        layout.addWidget(QLabel("What it would do", self))
        layout.addWidget(self.plan_view, 1)
        layout.addLayout(run_row)
        layout.addWidget(QLabel("Run result", self))
        layout.addWidget(self.result_view, 1)
        layout.addWidget(self.status_label)

        self._runner.cancelled.connect(self._on_cancelled)
        bind_context(self, manager, context)
        self.refresh_master_enable()

    # -- facts -------------------------------------------------------------
    @property
    def document(self) -> SequenceDocument | None:
        return self._document

    @property
    def run_result(self) -> SequenceRun | None:
        return self._run

    @property
    def running(self) -> bool:
        return self._running

    def master_enabled(self) -> bool:
        return bool(self._settings.guarded_operations_enabled)

    def set_context(self, context: SessionContext | None) -> None:
        self._context = context

    def _connected(self) -> bool:
        context = self._manager.active
        return context is not None and context.is_connected

    # -- the guard ----------------------------------------------------------
    def refresh_master_enable(self) -> None:
        """Follow the setting: loading and dry runs always work, a run only when it is on."""
        enabled = self.master_enabled()
        self.run_button.setEnabled(enabled and self._document is not None and not self._running)
        self.cancel_button.setEnabled(self._running)
        self.guard_label.setVisible(not enabled)
        if enabled:
            self.guard_label.setText("")
        else:
            self.guard_label.setText(operator_text.sequence_guarded_disabled_text())

    def _audit(self, operation: str, outcome: str, detail: str = "") -> None:
        tap = self._tap_provider() if self._tap_provider is not None else None
        if tap is not None:
            tap.note_audit(operation, outcome, detail)

    # -- load and dry run ---------------------------------------------------
    def choose_file(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Open sequence document",
            "",
            "Sequence documents (*.json);;All files (*)",
        )
        if path:
            self.path_edit.setText(path)

    def load(self) -> bool:
        path = self.path_edit.text().strip()
        if not path:
            self._set_status("Name a sequence document before loading it.")
            return False
        if self._load_handle is not None and self._load_handle.is_active:
            self._load_handle.cancel()
        if self._running:
            self._set_status("A sequence run is in progress; wait for it to finish before loading.")
            return False
        self._set_status(f"Loading {path}…")
        self._load_handle = self._runner.submit_call(
            load_sequence,
            path,
            on_done=self._on_loaded,
            on_error=self._on_load_error,
        )
        return True

    def _on_loaded(self, document: SequenceDocument) -> None:
        self._document = document
        self._run = None
        self.result_view.clear()
        self._rebuild_inputs(document)
        description = f" {document.description}" if document.description else ""
        gate = " Gate: yes." if document.has_gate else " No gate."
        self.document_label.setText(
            f"{document.name} — {len(document.steps)} step(s).{gate}{description}"
        )
        self._set_status("Document loaded; nothing has been sent.")
        self.refresh_master_enable()
        self.dry_run()

    def _on_load_error(self, message: str) -> None:
        self._document = None
        self._run = None
        self._rebuild_inputs(None)
        self.document_label.setText("No sequence loaded.")
        self.plan_view.clear()
        self.refresh_master_enable()
        self._set_status(f"The sequence could not be loaded: {message}")

    def _rebuild_inputs(self, document: SequenceDocument | None) -> None:
        while self.inputs_layout.rowCount():
            self.inputs_layout.removeRow(0)
        self.input_edits = {}
        if document is None or not document.inputs:
            self.inputs_box.setVisible(False)
            return
        for name, default in document.inputs.items():
            edit = QLineEdit(default, self.inputs_box)
            self.input_edits[name] = edit
            self.inputs_layout.addRow(QLabel(name, self.inputs_box), edit)
        self.inputs_box.setVisible(True)

    def _input_values(self) -> dict[str, str]:
        return {name: edit.text() for name, edit in self.input_edits.items()}

    def dry_run(self) -> bool:
        document = self._document
        if document is None:
            self._set_status("Load a sequence document before a dry run.")
            return False
        try:
            lines = document.dry_run(self._input_values())
        except SequenceError as exc:
            self._set_status(str(exc))
            return False
        self.plan_view.setPlainText("\n".join(lines))
        self._set_status("Dry run complete; nothing was sent.")
        return True

    # -- the run ------------------------------------------------------------
    def run(self) -> bool:
        if not self.master_enabled():
            self._refuse_guarded("sequence run")
            return False
        document = self._document
        if document is None:
            self._set_status("Load a sequence document before running it.")
            return False
        if self._running:
            self._set_status("A sequence run is already in progress in this page.")
            return False
        if not self._connected():
            self._set_status("Connect a session before running a sequence.")
            return False
        try:
            values = document.resolve(self._input_values())
        except SequenceError as exc:
            self._set_status(str(exc))
            return False
        if not ask_confirmation(
            self,
            "Run this sequence?",
            operator_text.sequence_run_confirmation(document.name, len(document.steps), document.has_gate),
        ):
            self._set_status("Nothing was sent: the sequence run was not confirmed.")
            return False
        context = self._manager.active
        assert context is not None
        authority = WriteAuthority("operator-dialog", "Sequences page")

        async def factory() -> SequenceRun:
            return await context.service.run_sequence(
                document, values=values, authorization=authority
            )

        key = self._runner.new_key()
        self._run_key = key
        self._running = True
        self._run = None
        self.result_view.clear()
        self.refresh_master_enable()
        self._set_status(f"Running {document.name!r}…")
        self._run_handle = self._runner.submit(
            factory, key=key, on_done=self._on_run_finished, on_error=self._on_run_error
        )
        return True

    def cancel(self) -> bool:
        if not self._running or self._run_handle is None:
            return False
        self._set_status("Cancelling the sequence run…")
        self._run_handle.cancel()
        return True

    def _finish_run(self) -> None:
        self._running = False
        self._run_handle = None
        self._run_key = ""
        self.refresh_master_enable()

    def _on_run_finished(self, run: SequenceRun) -> None:
        self._run = run
        self._finish_run()
        lines = [run.describe(), *run.lines()]
        self.result_view.setPlainText("\n".join(lines))
        self._audit("sequence", "completed" if run.ok else "failed", run.describe())
        self._set_status(run.describe())

    def _on_run_error(self, message: str) -> None:
        self._finish_run()
        self.result_view.setPlainText(message)
        self._audit("sequence", "failed", message)
        self._set_status(f"The sequence run failed: {message}")

    def _on_cancelled(self, key: str) -> None:
        if key != self._run_key:
            return
        self._finish_run()
        text = operator_text.sequence_cancelled_text()
        self.result_view.setPlainText(text)
        self._audit("sequence", "cancelled", text)
        self._set_status(text)

    def _refuse_guarded(self, operation: str) -> None:
        text = operator_text.guarded_operation_skipped_text(operation)
        self._audit("guarded-operation", "skipped", f"{operation}: guarded operations are off")
        self._set_status(text)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self._load_handle is not None and self._load_handle.is_active:
            self._load_handle.cancel()
        if self._run_handle is not None and self._run_handle.is_active:
            self._run_handle.cancel()


__all__ = ["SequencePage", "ask_confirmation"]
