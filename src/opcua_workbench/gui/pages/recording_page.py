"""Recording page: one recording per session, started and stopped by the operator.

The page owns a :class:`RecordingSession` (storage core plus tap). While it runs,
the session's monitor and event editors hand their notifications to the tap, so a
value is stored before any GUI truncation. The page shows the live counters and
every gap row, because a recording that dropped rows must never look complete.

The same page replays a recording file: pause, seek and speed over the rows that
were already stored. A replay reads the file only — it never constructs a client,
never resolves an endpoint and never contacts a server.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ... import defaults
from ...config import AppSettings, config_dir
from ...recording import (
    ExportResult,
    RecordingSession,
    RecordingTap,
    ReplayController,
    ReplayRow,
    export_csv,
    export_json,
    gap_rows,
)
from ...recording.query import value_rows
from ..async_runner import AsyncRunner
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from ..table_clipboard import install_table_copy
from .binding import bind_context

SUMMARY = "Record this session's monitor values and events into one SQLite document."
DETAIL = (
    "One writer thread, transactional batches. If the queue is full the newest row is dropped and a "
    "gap row records it, so the file never looks complete when it is not. A replay reads the file "
    "only and never contacts a server. Nothing about the server is queried for a recording and no "
    "lossless claim is made."
)

#: Rows the replay table keeps on screen; older ones are counted, never silently dropped.
REPLAY_VIEW_ROWS = 500
#: How often the replay timer advances the playhead (the controller never sleeps).
REPLAY_TICK_MS = 100
REPLAY_SPEEDS = (0.5, 1.0, 2.0, 5.0, 10.0)
REPLAY_COLUMNS = ("Offset", "Session", "Node", "Value", "Status")


def default_recording_path(session_id: str, now: datetime | None = None) -> Path:
    moment = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return config_dir() / "recordings" / f"{moment}-{session_id}.db"


def format_offset(offset_ns: int) -> str:
    """A replay offset as seconds from the first stored row."""
    return f"{offset_ns / 1e9:.3f} s"


class ReplayTableModel(QAbstractTableModel):
    """The replayed rows, bounded, with the number evicted from the view counted."""

    def __init__(self, parent: QWidget | None = None, max_rows: int = REPLAY_VIEW_ROWS) -> None:
        super().__init__(parent)
        self._rows: list[ReplayRow] = []
        self._max_rows = max(1, int(max_rows))
        self.dropped = 0

    def clear(self) -> None:
        self.beginResetModel()
        self._rows.clear()
        self.dropped = 0
        self.endResetModel()

    def append(self, rows: list[ReplayRow]) -> None:
        if not rows:
            return
        self.beginResetModel()
        self._rows.extend(rows)
        overflow = len(self._rows) - self._max_rows
        if overflow > 0:
            del self._rows[:overflow]
            self.dropped += overflow
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return len(REPLAY_COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        del role
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(REPLAY_COLUMNS):
            return REPLAY_COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        row = self._rows[index.row()]
        return (
            format_offset(row.offset_ns),
            row.session,
            row.node_id,
            row.value_text,
            row.status,
        )[index.column()]

    def row_at(self, row: int) -> ReplayRow | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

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
        self._failure_reported = False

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

        # -- replay (file only: no client, no endpoint, no server) -----------
        self.replay_load_button = QPushButton("Load recording", self)
        self.replay_load_button.clicked.connect(self.load_replay)
        self.play_button = QPushButton("Play", self)
        self.play_button.clicked.connect(self.toggle_play)
        self.play_button.setEnabled(False)
        self.export_json_button = QPushButton("Export JSON…", self)
        self.export_json_button.clicked.connect(self._on_export_json)
        self.export_csv_button = QPushButton("Export CSV…", self)
        self.export_csv_button.clicked.connect(self._on_export_csv)
        self.speed_combo = QComboBox(self)
        for speed in REPLAY_SPEEDS:
            self.speed_combo.addItem(f"{speed:g}×", speed)
        self.speed_combo.setCurrentIndex(REPLAY_SPEEDS.index(1.0))
        self.speed_combo.currentIndexChanged.connect(self._on_speed_changed)
        self.seek_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.setEnabled(False)
        self.seek_slider.setAccessibleName("Replay position")
        self.seek_slider.valueChanged.connect(self._on_seek)
        self._syncing_slider = False

        self.replay_model = ReplayTableModel(self)
        self.replay_view = QTableView(self)
        self.replay_view.setAccessibleName("Replayed values")
        self.replay_view.setModel(self.replay_model)
        self.replay_view.setAlternatingRowColors(True)
        self.replay_view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.replay_view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        install_table_copy(self.replay_view)

        self.replay_label = QLabel("Load a recording to replay it.", self)
        self.replay_label.setObjectName("mutedLabel")
        self.replay_label.setWordWrap(True)
        self.position_label = QLabel("0.000 s / 0.000 s", self)
        self.position_label.setObjectName("mutedLabel")

        replay_row = QHBoxLayout()
        replay_row.addWidget(self.replay_load_button)
        replay_row.addWidget(self.play_button)
        replay_row.addWidget(QLabel("Speed", self))
        replay_row.addWidget(self.speed_combo)
        replay_row.addWidget(self.seek_slider, 1)
        replay_row.addWidget(self.position_label)

        export_row = QHBoxLayout()
        export_row.addWidget(self.export_json_button)
        export_row.addWidget(self.export_csv_button)
        export_row.addStretch(1)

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
        layout.addWidget(QLabel("Replay", self))
        layout.addLayout(replay_row)
        layout.addWidget(self.replay_label)
        layout.addWidget(self.replay_view, 2)
        layout.addLayout(export_row)
        layout.addWidget(self.status_label)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh_counts)

        # The controller never sleeps: this timer is the only clock a replay has.
        self._replay: ReplayController | None = None
        self._replay_gaps: list[tuple[int, int, str]] = []
        self._delivered = 0
        self._replay_timer = QTimer(self)
        self._replay_timer.setInterval(REPLAY_TICK_MS)
        self._replay_timer.timeout.connect(self._tick)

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
        self._failure_reported = False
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

    # -- replay (the file only) --------------------------------------------
    @property
    def replay(self) -> ReplayController | None:
        return self._replay

    def load_replay(self) -> bool:
        """Load the file named above into a replay controller (reads, never sends)."""
        text = self.path_edit.text().strip()
        if not text:
            self._set_status("Name a recording file before loading it.")
            return False
        path = Path(text)
        if not path.is_file():
            self._set_status(f"There is no recording at {path}.")
            return False
        try:
            rows, truncated = value_rows(path, limit=defaults.RECORDING_MAX_REPLAY_ROWS)
            gaps = gap_rows(path)
        except (sqlite3.Error, ValueError, OSError) as exc:
            self._set_status(f"The recording could not be read: {exc}")
            return False
        controller = ReplayController(rows, speed=self.speed(), truncated=truncated)
        self._replay = controller
        self._replay_gaps = gaps
        self._delivered = 0
        self._stop_playback()
        self.replay_model.clear()
        self._refresh_replay_controls()
        self.replay_label.setText(self._describe_replay(controller, gaps))
        self._sync_position()
        self._set_status(
            f"Loaded {controller.row_count} row(s) from {path.name}. A replay reads this file only; "
            "it never connects to a server."
        )
        return True

    def _describe_replay(self, controller: ReplayController, gaps: list[tuple[int, int, str]]) -> str:
        parts = [
            f"{controller.row_count} row(s) over {format_offset(controller.span_ns)}, "
            f"speed {controller.speed:g}×"
        ]
        if controller.truncated:
            parts.append(
                f"The file holds more than {defaults.RECORDING_MAX_REPLAY_ROWS} row(s); only the "
                f"first {controller.row_count} are replayed."
            )
        dropped = sum(dropped for _at, dropped, _reason in gaps)
        if dropped:
            parts.append(
                f"The recording dropped {dropped} row(s) in {len(gaps)} gap(s); a replay cannot show "
                "what was never stored."
            )
        if controller.row_count == 0:
            parts.append("This file holds no value rows, so there is nothing to replay.")
        return " ".join(parts)

    def speed(self) -> float:
        data = self.speed_combo.currentData()
        return float(data) if data is not None else 1.0

    def toggle_play(self) -> None:
        controller = self._replay
        if controller is None:
            return
        if controller.playing:
            controller.pause()
            self._replay_timer.stop()
            self.play_button.setText("Play")
            self._set_status(f"Replay paused at {format_offset(controller.position_ns)}.")
            return
        if controller.finished:
            controller.reset()
            self.replay_model.clear()
            self._delivered = 0
            self._sync_position()
        controller.play()
        self._replay_timer.start()
        self.play_button.setText("Pause")
        self._set_status(
            f"Replaying at {controller.speed:g}× from {format_offset(controller.position_ns)}."
        )

    def _tick(self) -> None:
        controller = self._replay
        if controller is None or not controller.playing:
            self._replay_timer.stop()
            return
        rows = controller.take(REPLAY_TICK_MS * 1_000_000)
        if rows:
            self.replay_model.append(rows)
            self._delivered += len(rows)
        self._sync_position()
        if controller.finished:
            self._replay_timer.stop()
            # A finished replay is not playing: leaving it marked playing made the
            # next Play press look like a Pause.
            controller.pause()
            self.play_button.setText("Play")
            self._set_status(
                f"Replay finished: {self._delivered} row(s) shown. Nothing was sent to a server."
            )

    def _on_seek(self, value: int) -> None:
        controller = self._replay
        if controller is None or self._syncing_slider:
            return
        position = controller.seek(int(controller.span_ns * value / 1000))
        # The table shows the rows delivered since the last seek, so it is cleared
        # here rather than left holding rows from another part of the timeline.
        self.replay_model.clear()
        self._delivered = 0
        self._sync_position()
        self._set_status(
            f"Seeked to {format_offset(position)}; the table shows rows delivered from there."
        )

    def _on_speed_changed(self, _index: int) -> None:
        controller = self._replay
        if controller is None:
            return
        try:
            controller.speed = self.speed()
        except ValueError as exc:
            self._set_status(str(exc))
            return
        self.replay_label.setText(self._describe_replay(controller, self._replay_gaps))
        self._set_status(f"Replay speed is {controller.speed:g}×.")

    def _stop_playback(self) -> None:
        self._replay_timer.stop()
        self.play_button.setText("Play")
        if self._replay is not None:
            self._replay.pause()

    def _sync_position(self) -> None:
        controller = self._replay
        if controller is None:
            return
        state = controller.state()
        self._syncing_slider = True
        self.seek_slider.setValue(min(1000, int(round(state.progress * 1000))))
        self._syncing_slider = False
        shown = self.replay_model.rowCount()
        text = (
            f"{format_offset(state.position_ns)} / {format_offset(state.span_ns)} · "
            f"{self._delivered} of {state.row_count} row(s) delivered"
        )
        if self.replay_model.dropped:
            text += f" · table shows the last {shown} (dropped {self.replay_model.dropped})"
        self.position_label.setText(text)

    def _refresh_replay_controls(self) -> None:
        loaded = self._replay is not None and self._replay.row_count > 0
        self.play_button.setEnabled(loaded)
        self.seek_slider.setEnabled(loaded)

    # -- export (streamed, with the coverage block) -------------------------
    def _on_export_json(self) -> None:
        self._export("JSON export (*.json)", export_json, ".json")

    def _on_export_csv(self) -> None:
        self._export("CSV export (*.csv)", export_csv, ".csv")

    def _export(self, filters: str, writer, suffix: str) -> None:
        source = self.path_edit.text().strip()
        if not source:
            self._set_status("Name a recording file before exporting it.")
            return
        chosen, _selected = QFileDialog.getSaveFileName(
            self, "Export recording", f"{Path(source).stem}{suffix}", filters
        )
        if not chosen:
            return
        self._set_status(f"Exporting {Path(source).name}…")
        # The export streams the file, so the blocking work runs on the executor.
        self._runner.submit_call(
            writer,
            source,
            chosen,
            on_done=self._on_export_done,
            on_error=lambda exc: self._set_status(f"The export failed: {exc}"),
        )

    def _on_export_done(self, result: ExportResult) -> None:
        self._set_status(f"Wrote {result.path.name}: {result.coverage.describe()}")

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
        if stats.failed:
            self._last_stats += f" · the writer stopped: {stats.failure}"
            self._report_writer_failure(recording, stats.committed, stats.dropped, stats.failure)
        self.counts_label.setText(self._last_stats)
        self.gaps_view.setPlainText(self._read_gaps(recording.path))

    def _report_writer_failure(
        self, recording: RecordingSession, committed: int, dropped: int, failure: str
    ) -> None:
        """Say once that the writer stopped and stop claiming to be recording.

        The rows already committed stay in the file; nothing after the failure was
        written, and the page must not look like a running recording.
        """
        if self._failure_reported:
            return
        self._failure_reported = True
        self._timer.stop()
        self._refresh_controls()
        self._set_status(
            f"The recording stopped writing {recording.path.name}: {failure}. "
            f"{committed} row(s) were committed before that and {dropped} were not written; "
            "nothing more will be added to the file."
        )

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
        self._stop_playback()
        if self.is_recording():
            self.stop()
        self._timer.stop()


__all__ = [
    "REPLAY_SPEEDS",
    "REPLAY_VIEW_ROWS",
    "RecordingPage",
    "ReplayTableModel",
    "default_recording_path",
    "format_offset",
]
