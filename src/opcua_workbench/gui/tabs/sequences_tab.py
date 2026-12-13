"""Sequences page: run an operator-written control document against this session.

The page is deliberately device-neutral. It loads a ``.opcua-sequence.json``
document (the gate, preconditions and body are all inside that file), lets the
operator adjust the inputs, and runs, dry-runs or stops it. There is no armed
state and no per-write dialog: a write is sent only because a sequence step
asks for it, it is read back, and every step appears in the audit table.

Like the Write & call page, the actual sends sit behind the
guarded-operations master enable (``AppSettings.guarded_operations_enabled``):
while it is off **Run** and **Release gate now** are disabled and a banner
names the setting, but **Dry run** stays available because it resolves every
target and type and sends nothing. Turning the enable on sends nothing; the
run itself is what the operator then starts.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...config import AppSettings
from ...models import (
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_OUTCOME_UNKNOWN,
    STATUS_PASSED,
    STATUS_SKIPPED,
    Sequence,
    SequenceRun,
    SequenceStep,
    SequenceStepResult,
)
from ...opcua.client_service import OpcUaService
from ...operator_text import guarded_operations_disabled_text
from ...project import SequenceState
from ...sequence_document import SEQUENCE_FILE_FILTER, SequenceDocumentError, load_sequence_file
from ..async_runner import AsyncRunner, TaskHandle
from ..models_table import Cell, ModelTable
from ..tab_notice import TabNotice
from ..theme import mono_font
from .base import WorkbenchPage

_logger = logging.getLogger(__name__)

_STATUS_COLORS = {
    STATUS_PASSED: "#17603a",
    STATUS_FAILED: "#b3261e",
    STATUS_SKIPPED: "#8a5a00",
    STATUS_CANCELLED: "#5f6368",
    STATUS_OUTCOME_UNKNOWN: "#8a1c9c",
}


class SequencesPage(WorkbenchPage):
    """Loads, dry-runs and runs one operator-written sequence per session."""

    report_ready = Signal(str)

    def __init__(
        self,
        runner: AsyncRunner,
        service: OpcUaService,
        settings: AppSettings,
        *,
        recording_tap: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._service = service
        #: GUI-side connection state pushed by ``set_connected``.
        self._connected = False
        self._endpoint_url = ""
        #: Read live in :meth:`_refresh_actions` so the settings dialog can
        #: unlock the page without a rebuild (see ``refresh_master_enable``).
        self._settings = settings
        #: The session's recording tee; the page owns no recorder.
        self._recording_tap = recording_tap
        self._sequence: Sequence | None = None
        self._path: Path | None = None
        self._run: SequenceRun | None = None
        self._results: list[SequenceStepResult] = []
        self._handle: TaskHandle | None = None
        self._task_key: str | None = None
        self._pending_inputs: dict[str, str] = {}
        self._busy = False
        #: What the in-flight task is ("sequence.run" / "sequence.release"), so
        #: the audit row names the action that actually ran.
        self._submitted = ""

        self._build_ui()
        self._runner.cancelled.connect(self._on_cancelled)
        self.set_connected(False)

    # -- UI ----------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(14)
        outer.addWidget(self._build_settings_column(), 5)
        outer.addWidget(self._build_results_column(), 6)

    def _build_settings_column(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(10)

        title = QLabel("Sequences")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        layout.addWidget(
            TabNotice(
                "An operator-written document runs its preconditions, gate and body once; "
                "nothing is device-specific and nothing is retried.",
                "An operator-written document: preconditions (run before the gate; an assert is "
                "read-only, an ensure can write a prerequisite), an optional gate (acquire, "
                "keepalive, release) and the body. Nothing here is device-specific - the document "
                "holds the steps. A write is sent only because a step asks for it and is read "
                "back; every step is recorded. Runs and gate releases sit behind Settings → "
                "'Allow guarded operations'; a dry run always stays available and sends nothing.",
            )
        )

        # The master-enable banner: a disabled Run must always name its setting.
        self.disabled_banner = QLabel("")
        self.disabled_banner.setObjectName("errorLabel")
        self.disabled_banner.setWordWrap(True)
        self.disabled_banner.setAccessibleName("Guarded operations disabled")
        self.disabled_banner.hide()
        layout.addWidget(self.disabled_banner)

        file_box = QGroupBox("Sequence document")
        file_layout = QVBoxLayout(file_box)
        row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.path_edit.setPlaceholderText("No sequence loaded")
        row.addWidget(self.path_edit, 1)
        self.open_button = QPushButton("Open sequence…")
        self.open_button.clicked.connect(self._on_open)
        row.addWidget(self.open_button)
        self.reload_button = QPushButton("Reload")
        self.reload_button.clicked.connect(self._on_reload)
        row.addWidget(self.reload_button)
        file_layout.addLayout(row)
        self.name_label = QLabel("(no sequence loaded)")
        self.name_label.setStyleSheet("font-weight: 600;")
        file_layout.addWidget(self.name_label)
        self.description_label = QLabel("")
        self.description_label.setWordWrap(True)
        file_layout.addWidget(self.description_label)
        layout.addWidget(file_box)

        inputs_box = QGroupBox("Inputs (${name} placeholders)")
        inputs_layout = QVBoxLayout(inputs_box)
        # The Value column is the one editable cell: an input is the operator's
        # answer to the document, not a device change.
        self.inputs_table = ModelTable(
            ["Input", "Value"], editable_columns=(1,), accessible_name="Sequence inputs"
        )
        self.inputs_table.setSelectionMode(QAbstractItemView.SingleSelection)
        inputs_header = self.inputs_table.horizontalHeader()
        inputs_header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        inputs_header.setSectionResizeMode(1, QHeaderView.Stretch)
        inputs_layout.addWidget(self.inputs_table)
        self.inputs_hint = QLabel("This sequence declares no inputs.")
        self.inputs_hint.setWordWrap(True)
        inputs_layout.addWidget(self.inputs_hint)
        layout.addWidget(inputs_box)

        run_box = QGroupBox("Run")
        run_layout = QVBoxLayout(run_box)
        buttons = QHBoxLayout()
        self.dry_run_button = QPushButton("Dry run")
        self.dry_run_button.setToolTip("Resolve every target and type and send nothing.")
        self.dry_run_button.clicked.connect(lambda: self._on_run(dry_run=True))
        buttons.addWidget(self.dry_run_button)
        self.run_button = QPushButton("Run")
        self.run_button.setToolTip("Execute the sequence once. Nothing is retried.")
        self.run_button.clicked.connect(lambda: self._on_run(dry_run=False))
        buttons.addWidget(self.run_button)
        self.stop_button = QPushButton("Stop")
        self.stop_button.clicked.connect(self._on_stop)
        buttons.addWidget(self.stop_button)
        run_layout.addLayout(buttons)

        self.status_label = QLabel("Load a sequence to begin.")
        self.status_label.setWordWrap(True)
        run_layout.addWidget(self.status_label)

        gate_row = QHBoxLayout()
        self.gate_label = QLabel("Gate: not engaged")
        self.gate_label.setWordWrap(True)
        gate_row.addWidget(self.gate_label, 1)
        self.release_button = QPushButton("Release gate now")
        self.release_button.setToolTip("Execute the document's gate release steps once.")
        self.release_button.clicked.connect(self._on_release)
        gate_row.addWidget(self.release_button)
        run_layout.addLayout(gate_row)
        layout.addWidget(run_box)

        steps_box = QGroupBox("Document steps")
        steps_layout = QVBoxLayout(steps_box)
        self.steps_table = ModelTable(["Phase", "#", "Step", "Target / value"])
        self.steps_table.setSelectionMode(QAbstractItemView.SingleSelection)
        steps_header = self.steps_table.horizontalHeader()
        steps_header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        steps_header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        steps_header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        steps_header.setSectionResizeMode(3, QHeaderView.Stretch)
        steps_layout.addWidget(self.steps_table)
        layout.addWidget(steps_box, 1)

        scroll.setWidget(container)
        return scroll

    def _build_results_column(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        title = QLabel("Run timeline")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        self.summary_label = QLabel("No run yet.")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.results_table = ModelTable(["Phase", "Step", "Status", "ms", "Detail"])
        self.results_table.setSelectionMode(QAbstractItemView.SingleSelection)
        header = self.results_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.results_table.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.results_table, 3)

        details_label = QLabel("Step detail")
        layout.addWidget(details_label)
        self.details_view = QPlainTextEdit()
        self.details_view.setReadOnly(True)
        self.details_view.setFont(mono_font())
        layout.addWidget(self.details_view, 2)
        return container

    # -- connection state ---------------------------------------------------
    def set_connected(self, connected: bool, connection: Any = None) -> None:
        self._connected = bool(connected)
        if connection is not None:
            self._endpoint_url = str(getattr(connection, "endpoint_url", "") or "")
        if not connected:
            self._set_busy(False)
        self._refresh_actions()

    def refresh_master_enable(self) -> None:
        """Re-read the master enable after a settings change.

        The window calls this when Settings → "Allow guarded operations" is
        toggled, so Run and Release follow the shared ``AppSettings`` object
        without a rebuild. A dry run never followed the enable.
        """
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        connected = self._connected
        has_sequence = self._sequence is not None
        busy = self._busy
        # The master enable gates the RUNS and the gate release only. Opening,
        # reloading and the dry run (which sends nothing) stay available.
        guarded = bool(self._settings.guarded_operations_enabled)
        self.open_button.setEnabled(not busy)
        self.reload_button.setEnabled(has_sequence and self._path is not None and not busy)
        self.dry_run_button.setEnabled(connected and has_sequence and not busy)
        self.run_button.setEnabled(connected and has_sequence and not busy and guarded)
        self.stop_button.setEnabled(busy)
        has_release = has_sequence and bool(self._sequence and self._sequence.gate.off)
        self.release_button.setEnabled(connected and has_release and not busy and guarded)
        # A disabled Run must always say which setting owns it (see
        # operator_text.guarded_operations_disabled_text).
        show_banner = connected and not guarded
        self.disabled_banner.setVisible(show_banner)
        if show_banner:
            self.disabled_banner.setText(
                guarded_operations_disabled_text("Sequence runs and gate releases")
            )

    # -- document ------------------------------------------------------------
    def _on_open(self) -> None:
        start = str(self._path.parent) if self._path is not None else str(Path.cwd())
        path, _selected = QFileDialog.getOpenFileName(
            self, "Open sequence document", start, SEQUENCE_FILE_FILTER
        )
        if not path:
            return
        self.load_sequence(path)

    def _on_reload(self) -> None:
        if self._path is not None:
            self.load_sequence(self._path)

    def load_sequence(self, path: str | Path) -> bool:
        """Load and validate a sequence document; returns ``True`` when it is usable."""
        target = Path(path)
        try:
            sequence = load_sequence_file(target)
        except SequenceDocumentError as exc:
            QMessageBox.warning(self, "Sequence not loaded", str(exc))
            self._set_status(f"Sequence not loaded: {exc}", error=True)
            return False
        self._sequence = sequence
        self._path = target
        self.path_edit.setText(str(target))
        self.name_label.setText(sequence.name)
        self.description_label.setText(sequence.description or "")
        self._fill_inputs(self._pending_inputs)
        self._pending_inputs = {}
        self._fill_steps(sequence)
        self._clear_results()
        self._set_status(
            "Sequence loaded. Use Dry run to validate the targets, then Run to execute it once."
        )
        self.report_ready.emit(f"Sequence loaded: {sequence.name} ({target})")
        self._refresh_actions()
        return True

    def _fill_inputs(self, values: dict[str, str]) -> None:
        sequence = self._sequence
        names = sorted(sequence.inputs) if sequence is not None else []
        model = self.inputs_table.row_model
        model.clear()
        for name in names:
            default = sequence.inputs.get(name, "") if sequence is not None else ""
            value = values.get(name, default)
            model.append_row(
                [
                    Cell(text=str(name)),
                    Cell(text=str(value), tooltip=f"The value substituted for ${{{name}}}."),
                ]
            )
        self.inputs_hint.setVisible(not names)
        if not names:
            self.inputs_hint.setText("This sequence declares no inputs.")

    def current_inputs(self) -> dict[str, str]:
        model = self.inputs_table.row_model
        inputs: dict[str, str] = {}
        for row in range(model.rowCount()):
            name = model.cell_text(row, 0)
            if not name:
                continue
            inputs[name] = model.cell_text(row, 1)
        return inputs

    def _fill_steps(self, sequence: Sequence) -> None:
        rows: list[tuple[str, int, SequenceStep]] = []
        rows.extend(
            ("Precondition", index, step)
            for index, step in enumerate(sequence.preconditions, start=1)
        )
        rows.extend(("Gate on", index, step) for index, step in enumerate(sequence.gate.on, start=1))
        if sequence.gate.verify is not None:
            rows.append(("Gate verify", 1, sequence.gate.verify))
        if sequence.gate.keepalive is not None:
            rows.append(("Keepalive", 1, sequence.gate.keepalive))
        rows.extend(("Body", index, step) for index, step in enumerate(sequence.steps, start=1))
        rows.extend(("Gate off", index, step) for index, step in enumerate(sequence.gate.off, start=1))

        model = self.steps_table.row_model
        model.clear()
        for phase, index, step in rows:
            values = [phase, str(index), f"{step.kind} {step.id}".strip(), _step_target(step)]
            model.append_row([Cell(text=value, tooltip=step.note or "") for value in values])

    # -- running -------------------------------------------------------------
    def _master_enable_off(self, action: str) -> bool:
        """Refuse a guarded send while the master enable is off.

        The Run and Release buttons are already disabled in that state; this is
        the second half of the gate so a programmatic call cannot send either.
        It names the setting and records the refusal as audit evidence — a
        blocked send is never silent.
        """
        if bool(self._settings.guarded_operations_enabled):
            return False
        text = guarded_operations_disabled_text(action)
        self._set_status(text, error=True)
        self._note_audit(action, STATUS_SKIPPED, detail=text, authority="operator")
        return True

    def _note_audit(
        self,
        operation: str,
        outcome: str,
        *,
        target: str = "",
        detail: str = "",
        authority: str = "sequence-document",
    ) -> None:
        """Record one guarded-operation outcome on the session recording.

        The page owns no recorder: the workspace injects the tap (the same tee
        the monitor, events and Write & call pages use). A page without one (a
        bare unit test) simply keeps no audit row. The authority names what
        asked for the send: the sequence document for a run, the operator for a
        refusal of the master enable.
        """
        tap = getattr(self, "_recording_tap", None)
        if tap is None:
            return
        tap.note_audit(
            "guarded-operation",
            operation,
            outcome,
            target=target,
            detail=detail,
            authority=authority,
        )

    def _on_run(self, *, dry_run: bool) -> None:
        sequence = self._sequence
        if sequence is None:
            self._show_error("Load a sequence document first.")
            return
        if not self._connected:
            self._show_error("Connect to a server before running a sequence.")
            return
        # A dry run resolves targets and sends nothing, so it is not gated;
        # the real run is.
        if not dry_run and self._master_enable_off("Run sequence"):
            return

        self._clear_results()
        self._run = None
        self.summary_label.setText("Dry run in progress…" if dry_run else "Sequence in progress…")
        self._set_status(
            "Resolving targets (nothing is sent)…" if dry_run else "Preconditions…"
        )
        self._set_busy(True)

        key = self._runner.new_key()
        self._task_key = key
        self._submitted = "sequence.dry-run" if dry_run else "sequence.run"
        progress_callback = self._runner.progress_callback(key)
        inputs = self.current_inputs()

        def factory() -> Any:
            return self._service.run_sequence(
                sequence,
                inputs=inputs,
                dry_run=dry_run,
                on_step=progress_callback,
            )

        self._handle = self._submit(
            factory,
            key=key,
            on_done=self._on_run_done,
            on_error=self._on_run_error,
            on_progress=self._on_progress,
        )

    def _on_release(self) -> None:
        sequence = self._sequence
        if sequence is None or not sequence.gate.off:
            self._show_error("The loaded sequence defines no gate release steps.")
            return
        if not self._connected:
            self._show_error("Connect to a server before releasing a gate.")
            return
        if self._master_enable_off("Release sequence gate"):
            return
        self._clear_results()
        self._set_status("Releasing the gate…")
        self._set_busy(True)

        key = self._runner.new_key()
        self._task_key = key
        self._submitted = "sequence.release"
        inputs = self.current_inputs()

        def factory() -> Any:
            return self._service.release_sequence_gate(sequence, inputs=inputs)

        self._handle = self._submit(
            factory,
            key=key,
            on_done=self._on_run_done,
            on_error=self._on_run_error,
            on_progress=self._on_progress,
        )

    def _on_progress(self, payload: Any) -> None:
        if self._closed:
            return
        if not isinstance(payload, SequenceStepResult):
            return
        self._append_result(payload)
        self._set_status(f"{payload.step_id}: {payload.status}")

    def _on_run_done(self, run: SequenceRun) -> None:
        self._handle = None
        self._task_key = None
        self._run = run
        self._set_busy(False)
        self._fill_results(run.results)
        self.gate_label.setText(f"Gate: {run.gate_state or 'not involved'}")
        self.summary_label.setText(run.summary_text())
        self._set_status(
            "Dry run finished (nothing was sent)." if run.dry_run else "Run finished."
        )
        details = run.summary_text()
        if run.error:
            details += f"\n{run.error}"
        self.details_view.setPlainText(details)
        self.report_ready.emit(run.summary_text())
        if not run.dry_run:
            # A real run (or a gate release) changed the server, or tried to; a
            # dry run sent nothing and keeps no guarded-operation row.
            self._note_audit(
                self._submitted or "sequence.run",
                run.status,
                target=str(self._path or ""),
                detail=run.summary_text(),
            )

    def _on_run_error(self, message: str) -> None:
        self._handle = None
        self._task_key = None
        self._set_busy(False)
        self._show_error(f"Sequence failed: {message}")
        if self._run is None and self._sequence is not None and self._submitted != "sequence.dry-run":
            # The run died before producing a result; the steps that ran are
            # unknown, and the runner released the gate from its finally block.
            self._note_audit(
                self._submitted or "sequence.run",
                STATUS_OUTCOME_UNKNOWN,
                target=str(self._path or ""),
                detail=message,
            )

    def _on_cancelled(self, key: str) -> None:
        if self._closed or self._task_key is None or key != self._task_key:
            return
        self._handle = None
        self._task_key = None
        self._set_busy(False)
        run = self._service.last_sequence_run
        if run is not None:
            self._run = run
            self._fill_results(run.results)
            self.gate_label.setText(f"Gate: {run.gate_state or 'not involved'}")
            self.summary_label.setText(run.summary_text())
            if not run.dry_run:
                self._note_audit(
                    self._submitted or "sequence.run",
                    STATUS_CANCELLED,
                    target=str(self._path or ""),
                    detail=run.summary_text(),
                )
        self._set_status("Run cancelled. The steps that ran are listed; the gate was released.")

    def _on_stop(self) -> None:
        if self._handle is not None:
            self._set_status("Cancelling… the gate release still runs.")
            self._handle.cancel()
            self._handle = None
            self._refresh_actions()

    def _on_selection_changed(self) -> None:
        row = self.results_table.currentRow()
        if 0 <= row < len(self._results):
            self.details_view.setPlainText(json.dumps(self._results[row].to_dict(), indent=2))

    # -- results -------------------------------------------------------------
    def _clear_results(self) -> None:
        self._results = []
        self.results_table.row_model.clear()
        self.details_view.clear()
        self.gate_label.setText("Gate: not engaged")
        self.summary_label.setText("No run yet.")

    def _result_cells(self, result: SequenceStepResult) -> list[Cell]:
        color = _STATUS_COLORS.get(result.status)
        return [
            Cell(text=result.phase, tooltip=result.detail),
            Cell(text=result.step_id, tooltip=result.detail),
            Cell(text=result.status, tooltip=result.detail, foreground=QColor(color) if color else None),
            Cell(text=f"{result.duration_ms:.0f}", tooltip=result.detail),
            Cell(text=result.detail),
        ]

    def _fill_results(self, results: list[SequenceStepResult]) -> None:
        self._results = list(results)
        model = self.results_table.row_model
        model.clear()
        for result in self._results:
            model.append_row(self._result_cells(result))
        if self._results:
            self.results_table.selectRow(0)
            self._on_selection_changed()

    def _append_result(self, result: SequenceStepResult) -> None:
        self._results.append(result)
        self.results_table.row_model.append_row(self._result_cells(result))

    # -- helpers -------------------------------------------------------------
    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if not busy:
            self._handle = None
        self._refresh_actions()

    def _show_error(self, message: str) -> None:
        self._set_status(message, error=True)
        QMessageBox.warning(self, "Sequences", message)

    # -- shutdown ------------------------------------------------------------
    def shutdown(self) -> None:
        """Cancel a run in flight; the runner releases its gate from ``finally``.

        Closing the session must not leave a sequence on the worker loop, where
        its completion callback would target a widget that is about to be
        deleted.
        """
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None
        self._task_key = None
        super().shutdown()

    # -- project state -------------------------------------------------------
    def sequence_state(self) -> SequenceState:
        return SequenceState(
            path=str(self._path) if self._path is not None else "",
            inputs=self.current_inputs(),
        )

    def apply_sequence_state(self, state: SequenceState) -> None:
        """Restore the document path and inputs without loading, connecting or running anything."""
        self._pending_inputs = dict(state.inputs)
        if state.path and Path(state.path).is_file() and self.load_sequence(state.path):
            return
        if state.path:
            self.path_edit.setText(state.path)
            self._set_status(
                f"The project's sequence document is not available: {state.path}", error=True
            )


def _step_target(step: SequenceStep) -> str:
    """One-line description of a step's target and payload for the document table."""
    parts: list[str] = []
    if step.node_path:
        parts.append("path " + "/".join(step.node_path))
    elif step.node_id:
        parts.append(step.node_id)
    if step.kind == "call":
        parts.append(step.method_node_id or f"method {step.method_name}")
        if step.arguments:
            parts.append("(" + ", ".join(step.arguments) + ")")
    elif step.kind in ("write", "ensure"):
        parts.append(f"= {step.value}")
    elif step.kind in ("expect", "assert", "wait_until"):
        parts.append(f"expects {step.expected or step.value}")
    elif step.kind == "delay":
        parts.append(f"{step.seconds:g} s")
    if step.verify and step.kind == "write":
        parts.append("[read back]")
    if step.optional:
        parts.append("[optional]")
    return " · ".join(part for part in parts if part)
