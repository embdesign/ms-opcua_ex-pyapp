"""Recordings library: what this machine recorded, and retention as a plan.

The page owns no client and never contacts a server: a recording is a document on
disk. It lists the recording files of this machine, shows what each one holds, and
turns the retention settings into a **plan**. Nothing is removed by listing, by
refreshing or by planning — a deletion needs the operator's confirmation of the
named files.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ... import operator_text
from ...config import AppSettings, config_dir
from ...recording import (
    RecordingFile,
    RetentionPlan,
    RetentionPolicy,
    apply_retention,
    plan_retention,
    scan_recordings,
)
from ...recording.query import gap_rows, row_counts
from ...recording.schema import check_document, open_readonly
from ..tab_notice import TabNotice
from ..table_clipboard import install_table_copy

SUMMARY = "Recordings on this machine, and retention as a plan you confirm."
DETAIL = (
    "A recording is a document on disk: listing, planning and deleting it never contacts a server. "
    "Retention is off by default; when it is enabled this page shows which files it would remove and "
    "why, and removes only those after you confirm. A file that is not a recording is listed and "
    "never deleted."
)

COLUMNS = ("Recording", "Size", "Modified", "Values", "Gaps", "State")
_NOT_A_RECORDING = "not a recording"


def default_recordings_dir() -> Path:
    return config_dir() / "recordings"


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1_048_576:
        return f"{size_bytes / 1024:.1f} KiB"
    return f"{size_bytes / 1_048_576:.1f} MiB"


def format_moment(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


@dataclass(frozen=True, slots=True)
class LibraryEntry:
    """One file on disk with what the recording document says about it."""

    file: RecordingFile
    values: int | None = None
    gaps: int | None = None
    state: str = ""

    @property
    def is_recording(self) -> bool:
        return self.values is not None


class RecordingTableModel(QAbstractTableModel):
    """The library listing: a document per row, never a live object."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[LibraryEntry] = []

    def set_entries(self, entries: list[LibraryEntry]) -> None:
        self.beginResetModel()
        self._rows = list(entries)
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        del role
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(COLUMNS):
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        entry = self._rows[index.row()]
        return (
            entry.file.path.name,
            format_size(entry.file.size_bytes),
            format_moment(entry.file.modified_ns),
            "" if entry.values is None else entry.values,
            "" if entry.gaps is None else entry.gaps,
            entry.state,
        )[index.column()]

    def entry_at(self, row: int) -> LibraryEntry | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def entries(self) -> list[LibraryEntry]:
        return list(self._rows)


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


class RecordingsPage(QWidget):
    """The library table, the retention settings in words, and the confirmed plan."""

    status_changed = Signal(str)

    def __init__(
        self,
        settings: AppSettings,
        parent: QWidget | None = None,
        *,
        directory: Path | None = None,
        protected_provider: Callable[[], set[Path]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._directory = directory or default_recordings_dir()
        self._protected_provider = protected_provider
        self._plan: RetentionPlan | None = None

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.refresh_button = QPushButton("Refresh", self)
        self.refresh_button.clicked.connect(self.refresh)
        self.plan_button = QPushButton("Plan retention", self)
        self.plan_button.clicked.connect(self.plan)
        self.delete_button = QPushButton("Delete planned files…", self)
        self.delete_button.clicked.connect(self.delete_planned)
        self.delete_button.setEnabled(False)

        actions = QHBoxLayout()
        actions.addWidget(self.refresh_button)
        actions.addWidget(self.plan_button)
        actions.addWidget(self.delete_button)
        actions.addStretch(1)

        self.model = RecordingTableModel(self)
        self.view = QTableView(self)
        self.view.setAccessibleName("Recordings on this machine")
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        install_table_copy(self.view)

        self.policy_label = QLabel("", self)
        self.policy_label.setObjectName("mutedLabel")
        self.policy_label.setWordWrap(True)
        self.plan_view = QPlainTextEdit(self)
        self.plan_view.setReadOnly(True)
        self.plan_view.setPlaceholderText("Plan retention to see what it would remove.")
        self.plan_view.setMinimumHeight(100)
        self.status_label = QLabel("", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addWidget(QLabel(f"Recordings in {self._directory}", self))
        layout.addLayout(actions)
        layout.addWidget(self.view, 2)
        layout.addWidget(self.policy_label)
        layout.addWidget(QLabel("Retention plan", self))
        layout.addWidget(self.plan_view, 1)
        layout.addWidget(self.status_label)

        self.refresh()

    # -- facts ------------------------------------------------------------
    def directory(self) -> Path:
        return self._directory

    def policy(self) -> RetentionPolicy:
        """The policy the settings describe; ``enabled`` is off unless set."""
        megabytes = max(0, int(self._settings.recording_retention_megabytes))
        return RetentionPolicy(
            enabled=bool(self._settings.recording_retention_enabled),
            max_age_days=float(self._settings.recording_retention_days),
            max_bytes=megabytes * 1_048_576 if megabytes else None,
        )

    def plan_state(self) -> RetentionPlan | None:
        return self._plan

    # -- listing ----------------------------------------------------------
    def refresh(self) -> None:
        files, problems = scan_recordings(self._directory)
        entries = [_describe(item) for item in files]
        self.model.set_entries(entries)
        self._plan = None
        self.plan_view.clear()
        self.delete_button.setEnabled(False)
        self.policy_label.setText(self.policy().describe())

        recordings = sum(1 for entry in entries if entry.is_recording)
        text = f"{len(entries)} file(s) in this directory, {recordings} of them a recording."
        foreign = len(entries) - recordings
        if foreign:
            text += f" {foreign} file(s) are not a recording and are never deleted here."
        if problems:
            text += " Problems: " + "; ".join(problems)
        self._set_status(text)

    # -- retention ---------------------------------------------------------
    def plan(self) -> RetentionPlan:
        """Build the plan from the settings and show every decision with its reason."""
        files, problems = scan_recordings(self._directory)
        entries = [_describe(item) for item in files]
        self.model.set_entries(entries)
        recordings = [entry.file for entry in entries if entry.is_recording]
        policy = self.policy()
        active = self._protected_provider() if self._protected_provider is not None else set()
        plan = plan_retention(recordings, policy, time.time_ns(), protected=active)
        self._plan = plan
        self.policy_label.setText(policy.describe())
        self.plan_view.setPlainText(self._plan_text(plan, entries, problems))
        self.delete_button.setEnabled(bool(plan.deletions))
        self._set_status(plan.describe())
        if not policy.enabled:
            self._set_status(operator_text.retention_off_text())
        return plan

    def _plan_text(self, plan: RetentionPlan, entries: list[LibraryEntry], problems: list[str]) -> str:
        lines = [plan.policy.describe()]
        if not plan.decisions:
            lines.append("No recording file was found, so there is nothing to consider.")
        for decision in plan.decisions:
            verdict = "REMOVE" if decision.deletes else "keep"
            lines.append(
                f"{verdict}  {decision.file.path.name}  ({format_size(decision.file.size_bytes)}, "
                f"{format_moment(decision.file.modified_ns)}) — {decision.reason}"
            )
        foreign = [entry for entry in entries if not entry.is_recording]
        if foreign:
            lines.append(
                "Skipped (not a recording, never deleted here): "
                + ", ".join(entry.file.path.name for entry in foreign)
            )
        if plan.problems:
            lines.extend(f"Problem: {problem}" for problem in plan.problems)
        if problems:
            lines.extend(f"Problem: {problem}" for problem in problems)
        return "\n".join(lines)

    def delete_planned(self) -> bool:
        """Remove exactly the files the current plan names, after a confirmation."""
        plan = self._plan
        if plan is None or not plan.deletions:
            self._set_status("There is no plan with files to remove; plan retention first.")
            return False
        names = [decision.file.path.name for decision in plan.deletions]
        if not ask_confirmation(
            self,
            "Delete recorded files?",
            operator_text.retention_confirmation_text(names, plan.freed_bytes),
        ):
            self._set_status("Nothing was deleted: the plan was not confirmed.")
            return False
        result = apply_retention(plan, authorized_by="operator dialog: Recordings page")
        self._plan = None
        self.delete_button.setEnabled(False)
        self.refresh()
        self._set_status(f"Retention: {result.describe()}")
        return True

    # -- helpers -----------------------------------------------------------
    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        """Nothing is running here; a pending plan is simply dropped."""
        self._plan = None
        self.delete_button.setEnabled(False)


def _describe(file: RecordingFile) -> LibraryEntry:
    """Read one recording's document identity and counts; never assume it is one."""
    try:
        connection = open_readonly(file.path)
        try:
            check_document(connection)
            counts = row_counts(file.path)
            gaps = len(gap_rows(file.path))
        finally:
            connection.close()
    except FileNotFoundError:
        return LibraryEntry(file, state="missing")
    except (sqlite3.Error, ValueError) as exc:
        return LibraryEntry(file, state=f"{_NOT_A_RECORDING}: {exc}")
    return LibraryEntry(file, values=counts.get("value_samples", 0), gaps=gaps, state="recording")


__all__ = [
    "COLUMNS",
    "LibraryEntry",
    "RecordingTableModel",
    "RecordingsPage",
    "ask_confirmation",
    "default_recordings_dir",
    "format_moment",
    "format_size",
]
