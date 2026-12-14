"""Recording page: one recording per session, started and stopped by the operator.

The page owns a :class:`RecordingSession` (storage core plus tap). While it runs,
the session's monitor and event editors hand their notifications to the tap, so a
value is stored before any GUI truncation. The page shows the live counters and
every gap row, because a recording that dropped rows must never look complete.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...config import AppSettings, config_dir
from ...recording import RecordingSession, RecordingTap, gap_rows
from ..async_runner import AsyncRunner
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from .binding import bind_context

SUMMARY = "Record this session's monitor values and events into one SQLite document."
DETAIL = (
    "One writer thread, transactional batches. If the queue is full the newest row is dropped and a "
    "gap row records it, so the file never looks complete when it is not. Nothing about the server "
    "is queried for a recording and no lossless claim is made."
)


def default_recording_path(session_id: str, now: datetime | None = None) -> Path:
    moment = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return config_dir() / "recordings" / f"{moment}-{session_id}.db"


class RecordingPage(QWidget):
    """File field, Start/Stop, live counters and the gap list."""

    status_changed = Signal(str)

    def __init__(
        self,
        runner: AsyncRunner,
        manager: SessionManager,
        settings: AppSettings,
        parent: QWidget | None = None,
        *,
        context: SessionContext | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._manager = manager
        self._settings = settings
        self._context: SessionContext | None = None
        self._recording: RecordingSession | None = None
        self._last_stats = ""

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.path_edit = QLineEdit(self)
        self.path_edit.setPlaceholderText("Recording file (.db)")
        self.browse_button = QPushButton("Browse…", self)
        self.browse_button.clicked.connect(self._on_browse)
        self.start_button = QPushButton("Start recording", self)
        self.start_button.clicked.connect(self.start)
        self.stop_button = QPushButton("Stop recording", self)
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.setEnabled(False)

        row = QHBoxLayout()
        row.addWidget(QLabel("Recording file", self))
        row.addWidget(self.path_edit, 1)
        row.addWidget(self.browse_button)

        actions = QHBoxLayout()
        actions.addWidget(self.start_button)
        actions.addWidget(self.stop_button)
        actions.addStretch(1)

        self.counts_label = QLabel("Nothing recorded yet.", self)
        self.counts_label.setObjectName("mutedLabel")
        self.counts_label.setWordWrap(True)
        self.gaps_view = QPlainTextEdit(self)
        self.gaps_view.setReadOnly(True)
        self.gaps_view.setPlaceholderText("No gap was recorded.")
        self.gaps_view.setMinimumHeight(80)
        self.status_label = QLabel("Name a file, then Start recording.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addLayout(row)
        layout.addLayout(actions)
        layout.addWidget(self.counts_label)
        layout.addWidget(QLabel("Gaps", self))
        layout.addWidget(self.gaps_view, 1)
        layout.addWidget(self.status_label)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh_counts)

        bind_context(self, manager, context)
        self._refresh_controls()

    # -- facts ------------------------------------------------------------
    @property
    def recording(self) -> RecordingSession | None:
        return self._recording

    def tap(self) -> RecordingTap | None:
        """The tap the session's monitor/event editors should feed, if recording."""
        recording = self._recording
        if recording is None or not recording.active:
            return None
        return recording.tap

    def is_recording(self) -> bool:
        return self._recording is not None and self._recording.active

    def set_context(self, context: SessionContext | None) -> None:
        self._context = context
        if not self.path_edit.text().strip():
            session_id = context.session_id if context is not None else "session"
            self.path_edit.setText(str(default_recording_path(session_id)))

    # -- actions ----------------------------------------------------------
    def _on_browse(self) -> None:
        chosen, _filter = QFileDialog.getSaveFileName(
            self, "Recording file", self.path_edit.text(), "Recordings (*.db)"
        )
        if chosen:
            self.path_edit.setText(chosen)

    def start(self) -> bool:
        if self.is_recording():
            return False
        text = self.path_edit.text().strip()
        if not text:
            self._set_status("Name a recording file before starting.")
            return False
        session_id = self._context.session_id if self._context is not None else "session"
        recording = RecordingSession(Path(text), session_id)
        try:
            recording.start()
        except OSError as exc:
            self._set_status(f"The recording could not be started: {exc}")
            return False
        self._recording = recording
        self._timer.start()
        self._refresh_controls()
        self._set_status(
            f"Recording into {recording.path}. Values and events of this session are stored as they "
            "arrive; nothing is queried from the server for the recording."
        )
        self.refresh_counts()
        return True

    def stop(self) -> bool:
        recording = self._recording
        if recording is None or not recording.active:
            return False
        stats = recording.stop()
        self._timer.stop()
        self._refresh_controls()
        self._set_status(
            f"Recording stopped: {stats.committed} row(s) committed, {stats.dropped} dropped, "
            f"{stats.batches} batch(es), {stats.gaps} gap(s)."
        )
        self.refresh_counts()
        return True

    # -- counters ---------------------------------------------------------
    def refresh_counts(self) -> None:
        recording = self._recording
        if recording is None:
            return
        stats = recording.stats()
        self._last_stats = (
            f"{stats.committed} row(s) committed, {stats.dropped} dropped, "
            f"{stats.batches} batch(es), {stats.gaps} gap(s) of {stats.offered} offered"
        )
        self.counts_label.setText(self._last_stats)
        self.gaps_view.setPlainText(self._read_gaps(recording.path))

    def _read_gaps(self, path: Path) -> str:
        try:
            rows = gap_rows(path)
        except Exception as exc:  # pragma: no cover - the file was just opened for writing
            return f"The recording could not be re-opened: {exc}"
        if not rows:
            return ""
        return "\n".join(
            f"{datetime.fromtimestamp(at / 1e9, UTC).isoformat()}: {dropped} row(s) dropped "
            f"({reason})"
            for at, dropped, reason in rows
        )

    # -- state ------------------------------------------------------------
    def _refresh_controls(self) -> None:
        recording = self.is_recording()
        self.start_button.setEnabled(not recording)
        self.stop_button.setEnabled(recording)
        self.path_edit.setEnabled(not recording)
        self.browse_button.setEnabled(not recording)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self.is_recording():
            self.stop()
        self._timer.stop()


__all__ = ["RecordingPage", "default_recording_path"]
