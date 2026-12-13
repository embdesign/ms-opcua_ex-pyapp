"""Window-level **Recordings** page: open, query, trend, replay and export recordings.

This page owns no client, no subscription and no session: it reads recording
files **offline** through :class:`~opcua_workbench.recording.RecordingCatalog`,
which opens the database read-only (``mode=ro``). Opening a recording, replaying
it or plotting its trend contacts no device — a replay is a view of rows that
are already on disk, and the page labels it as such
(:func:`~opcua_workbench.operator_text.recording_replay_text`).

The library lists the files in the folder the operator points it at (plus any
file added manually); it never deletes anything unless the operator asks.
Retention stays manual by default: the opt-in age/size budget is applied only
when the setting says so, and the page reports what a pass did — or that it was
asked to do nothing (:func:`~opcua_workbench.operator_text.recording_retention_text`).

Every blocking read (SQLite, export, retention) runs on the runner's executor
through ``submit_call``; the GUI thread only touches widgets.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ...config import AppSettings
from ...defaults import (
    DEFAULT_RECORDING_QUERY_ROWS,
    DEFAULT_REPLAY_SPEED,
    MAX_REPLAY_SPEED,
    MIN_REPLAY_SPEED,
    REPLAY_TICK_MS,
)
from ...operator_text import (
    RECORDING_NO_LOSSLESS_CLAIM,
    recording_export_text,
    recording_replay_text,
    recording_retention_text,
)
from ...recording import (
    RecordingCatalog,
    ReplayController,
    delete_segment,
    export_recording_csv,
    export_recording_json,
    prune,
)
from ..async_runner import AsyncRunner
from ..models_table import Cell, ModelTable
from ..tab_notice import TabNotice
from ..theme import mono_font
from ..trend_chart import TrendChart

_logger = logging.getLogger(__name__)

#: What the viewer can show for one segment, in selector order.
VIEW_KINDS = ("Values", "Events", "Connections", "Audits", "Gaps")

#: The kinds the CSV writer supports (``recording.export`` refuses the others).
_CSV_KINDS = ("Values", "Events")

#: Custom cell role under which a library row stores its file path.
_PATH_ROLE = Qt.UserRole + 21


class RecordingsTab(QWidget):
    """Open and analyse saved recordings — offline, read-only, no device contact."""

    def __init__(
        self,
        runner: AsyncRunner,
        settings: AppSettings | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._settings = settings if settings is not None else AppSettings()
        #: Paths the library knows about, newest first. Only what the operator added.
        self._paths: list[Path] = []
        #: The recording currently open. No connection is kept: a SQLite
        #: connection belongs to the thread that opened it, so every read
        #: opens its own short-lived catalog **on the executor thread**.
        self._path: Path | None = None
        #: The segment table of the open recording, read once when it opened.
        self._segments: list[Any] = []
        self._segment_id: int | None = None
        self._replay: ReplayController | None = None
        self._replay_playing = False
        #: The action a click asked for while the timeline is still being built.
        self._replay_pending: str | None = None
        self._closed = False
        #: The library is listed the first time the page is shown, never at
        #: construction: building a page must not require a running runner or
        #: touch the disk (a window can be constructed with a stopped runner).
        self._library_loaded = False
        self._replay_timer = QTimer(self)
        self._replay_timer.setInterval(REPLAY_TICK_MS)
        self._replay_timer.timeout.connect(self._on_replay_tick)
        self._last_tick_ms = 0.0

        self._build_ui()

    # -- construction ------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """List the library the first time the page actually becomes visible.

        A page hidden in the window's stack (or a window built on a stopped
        runner) never reaches here, so construction and a hidden page perform no
        disk or runner work. The *List* button and the folder field re-run it.
        """
        super().showEvent(event)
        if not self._library_loaded and not self._closed:
            self._library_loaded = True
            self._refresh_library()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        title = QLabel("Recordings")
        title.setObjectName("sectionTitle")
        outer.addWidget(title)
        outer.addWidget(
            TabNotice(
                "Open a saved recording and query, trend, replay or export it — offline, without a device.",
                "Every read here opens the recording file read-only. Opening, replaying or plotting a "
                "recording never connects, subscribes or sends. " + RECORDING_NO_LOSSLESS_CLAIM,
            )
        )

        # -- library -------------------------------------------------------
        library_box = QGroupBox("Library")
        library_layout = QVBoxLayout(library_box)
        row = QHBoxLayout()
        row.addWidget(QLabel("Recording folder"))
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("folder containing recording .db files")
        self.folder_edit.setAccessibleName("Recording folder to list")
        self.folder_edit.setText(str(self._settings.recording_directory or ""))
        self.folder_edit.returnPressed.connect(self._refresh_library)
        row.addWidget(self.folder_edit, 1)
        self.browse_folder_btn = QPushButton("Browse…")
        self.browse_folder_btn.setAccessibleName("Browse for a recording folder")
        self.browse_folder_btn.clicked.connect(self._browse_folder)
        row.addWidget(self.browse_folder_btn)
        self.list_btn = QPushButton("List")
        self.list_btn.setAccessibleName("List recordings in the folder")
        self.list_btn.clicked.connect(self._refresh_library)
        row.addWidget(self.list_btn)
        self.add_file_btn = QPushButton("Add file…")
        self.add_file_btn.setAccessibleName("Add a recording file")
        self.add_file_btn.clicked.connect(self._add_file)
        row.addWidget(self.add_file_btn)
        library_layout.addLayout(row)

        self.library_table = ModelTable(
            ("File", "Name", "Session", "Endpoint", "Started", "State", "Values", "Events", "Dropped"),
            mono_columns=(4, 6, 7, 8),
            accessible_name="Table: recordings",
        )
        self.library_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.library_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.library_table.itemSelectionChanged.connect(self._on_library_selected)
        library_layout.addWidget(self.library_table)

        actions = QHBoxLayout()
        self.open_btn = QPushButton("Open in viewer")
        self.open_btn.setAccessibleName("Open the selected recording")
        self.open_btn.clicked.connect(self._open_selected)
        self.open_btn.setEnabled(False)
        actions.addWidget(self.open_btn)
        self.delete_btn = QPushButton("Delete segment…")
        self.delete_btn.setAccessibleName("Delete the selected segment")
        self.delete_btn.clicked.connect(self._delete_segment)
        self.delete_btn.setEnabled(False)
        actions.addWidget(self.delete_btn)
        self.prune_btn = QPushButton("Apply retention…")
        self.prune_btn.setAccessibleName("Apply the opt-in retention budget")
        self.prune_btn.clicked.connect(self._prune)
        self.prune_btn.setEnabled(False)
        actions.addWidget(self.prune_btn)
        actions.addStretch(1)
        library_layout.addLayout(actions)
        outer.addWidget(library_box, 1)

        # -- viewer --------------------------------------------------------
        viewer_box = QGroupBox("Viewer")
        viewer_layout = QVBoxLayout(viewer_box)
        view_row = QHBoxLayout()
        view_row.addWidget(QLabel("Segment"))
        self.segment_combo = QComboBox()
        self.segment_combo.setAccessibleName("Recording segment")
        self.segment_combo.currentIndexChanged.connect(self._on_segment_changed)
        view_row.addWidget(self.segment_combo)
        view_row.addWidget(QLabel("Show"))
        self.kind_combo = QComboBox()
        self.kind_combo.addItems(VIEW_KINDS)
        self.kind_combo.setAccessibleName("Recording viewer table")
        self.kind_combo.currentTextChanged.connect(lambda _text: self._load_rows())
        view_row.addWidget(self.kind_combo)
        view_row.addWidget(QLabel("Node filter"))
        self.node_filter_edit = QLineEdit()
        self.node_filter_edit.setPlaceholderText("empty = all nodes")
        self.node_filter_edit.setAccessibleName("Recording viewer node filter")
        self.node_filter_edit.setFixedWidth(180)
        self.node_filter_edit.returnPressed.connect(self._load_rows)
        view_row.addWidget(self.node_filter_edit)
        self.reload_btn = QPushButton("Reload")
        self.reload_btn.setAccessibleName("Reload the viewer table")
        self.reload_btn.clicked.connect(self._load_rows)
        view_row.addWidget(self.reload_btn)
        view_row.addStretch(1)
        self.rows_label = QLabel("")
        self.rows_label.setAccessibleName("Recording viewer row count")
        view_row.addWidget(self.rows_label)
        viewer_layout.addLayout(view_row)

        self.viewer_table = ModelTable(
            ("Time", "Node", "Value"),
            max_rows=DEFAULT_RECORDING_QUERY_ROWS,
            mono_columns=(0, 1, 2),
            accessible_name="Table: recording viewer rows",
        )
        viewer_layout.addWidget(self.viewer_table)

        # -- replay --------------------------------------------------------
        replay_row = QHBoxLayout()
        self.play_btn = QPushButton("Play")
        self.play_btn.setAccessibleName("Play or pause the replay")
        self.play_btn.clicked.connect(self._toggle_play)
        replay_row.addWidget(self.play_btn)
        self.step_btn = QPushButton("Step")
        self.step_btn.setAccessibleName("Step one replay row")
        self.step_btn.clicked.connect(self._step)
        replay_row.addWidget(self.step_btn)
        self.rewind_btn = QPushButton("Rewind")
        self.rewind_btn.setAccessibleName("Rewind the replay")
        self.rewind_btn.clicked.connect(self._rewind)
        replay_row.addWidget(self.rewind_btn)
        replay_row.addWidget(QLabel("Speed"))
        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setRange(MIN_REPLAY_SPEED, MAX_REPLAY_SPEED)
        self.speed_spin.setSingleStep(0.5)
        self.speed_spin.setValue(DEFAULT_REPLAY_SPEED)
        self.speed_spin.setSuffix("×")
        self.speed_spin.setAccessibleName("Replay speed")
        self.speed_spin.valueChanged.connect(self._on_speed_changed)
        replay_row.addWidget(self.speed_spin)
        replay_row.addWidget(QLabel("Seek"))
        self.seek_slider = QSlider(Qt.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setAccessibleName("Replay seek (ms)")
        self.seek_slider.sliderReleased.connect(self._on_seek)
        replay_row.addWidget(self.seek_slider, 1)
        viewer_layout.addLayout(replay_row)

        self.replay_label = QLabel("Replay: not started.")
        self.replay_label.setObjectName("hintLabel")
        self.replay_label.setAccessibleName("Replay status")
        viewer_layout.addWidget(self.replay_label)

        # -- trend + export ------------------------------------------------
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Trend node"))
        self.trend_node_edit = QLineEdit()
        self.trend_node_edit.setPlaceholderText("node id to trend")
        self.trend_node_edit.setAccessibleName("Recording viewer trend node")
        self.trend_node_edit.setFixedWidth(200)
        bottom.addWidget(self.trend_node_edit)
        self.plot_btn = QPushButton("Plot trend")
        self.plot_btn.setAccessibleName("Plot the recording trend")
        self.plot_btn.clicked.connect(self._plot_trend)
        bottom.addWidget(self.plot_btn)
        bottom.addStretch(1)
        self.export_json_btn = QPushButton("Export JSON…")
        self.export_json_btn.setAccessibleName("Export the segment as JSON")
        self.export_json_btn.clicked.connect(lambda: self._export("json"))
        bottom.addWidget(self.export_json_btn)
        self.export_csv_btn = QPushButton("Export CSV…")
        self.export_csv_btn.setAccessibleName("Export the segment as CSV")
        self.export_csv_btn.clicked.connect(lambda: self._export("csv"))
        bottom.addWidget(self.export_csv_btn)
        viewer_layout.addLayout(bottom)

        self.trend_chart = TrendChart()
        self.trend_chart.setAccessibleName("Recording viewer trend chart")
        self.trend_chart.clear("Open a recording, then plot a node's stored values.")
        viewer_layout.addWidget(self.trend_chart)
        outer.addWidget(viewer_box, 2)

        self.status_label = QLabel("No recording is open.")
        self.status_label.setObjectName("hintLabel")
        self.status_label.setAccessibleName("Recordings status")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)

    # -- status ------------------------------------------------------------
    def _set_status(self, message: str, *, error: bool = False) -> None:
        self.status_label.setText(("⚠ " if error else "") + message)
        self.status_label.setObjectName("errorLabel" if error else "hintLabel")
        style = self.status_label.style()
        style.unpolish(self.status_label)
        style.polish(self.status_label)

    # -- library -----------------------------------------------------------
    def _browse_folder(self) -> None:
        start = self.folder_edit.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Recording folder", start)
        if chosen:
            self.folder_edit.setText(chosen)
            self._refresh_library()

    def _add_file(self) -> None:
        start = self.folder_edit.text().strip() or str(Path.home())
        chosen, _filter = QFileDialog.getOpenFileName(
            self, "Add a recording", start, "OPC UA Workbench recording (*.db);;All files (*)"
        )
        if chosen:
            self._remember(Path(chosen))
            self._refresh_library()
            self._select_path(Path(chosen))

    def _remember(self, path: Path) -> None:
        if path in self._paths:
            self._paths.remove(path)
        self._paths.insert(0, path)

    def _refresh_library(self) -> None:
        """List the recording files in the chosen folder, newest first.

        Listing opens each file read-only to read its identity; a file that is
        not a recording (or is unreadable) is named in the status line rather
        than shown as an empty row.
        """
        folder_text = self.folder_edit.text().strip()
        found: list[Path] = []
        if folder_text:
            folder = Path(folder_text)
            if folder.is_dir():
                try:
                    found = sorted(folder.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
                except OSError:  # a folder that cannot be listed says so
                    self._set_status(f"The folder {folder} could not be listed.", error=True)
                    return
        merged: list[Path] = []
        for path in [*found, *self._paths]:
            if path not in merged:
                merged.append(path)
        self._paths = merged
        paths = list(self._paths)

        def read() -> tuple[list[list[Cell]], list[str]]:
            # Opening each file is SQLite work: it runs on the executor, and the
            # catalog is opened and closed inside this one call — same thread.
            rows: list[list[Cell]] = []
            unreadable: list[str] = []
            for path in paths:
                info = _library_row(path)
                if info is None:
                    unreadable.append(path.name)
                    continue
                rows.append(info)
            return rows, unreadable

        self._runner.submit_call(
            read,
            on_done=self._on_library_rows,
            on_error=lambda m: self._set_status(f"The folder could not be listed: {m}", error=True),
        )

    def _on_library_rows(self, result: tuple[list[list[Cell]], list[str]]) -> None:
        if self._closed:
            return
        rows, unreadable = result
        self.library_table.row_model.set_rows(rows)
        if unreadable:
            self._set_status(
                f"{len(rows)} recording(s) listed; {len(unreadable)} file(s) were not readable "
                f"as recordings ({', '.join(unreadable[:3])})."
            )
        else:
            self._set_status(f"{len(rows)} recording(s) listed.")

    def _selected_path(self) -> Path | None:
        row = self.library_table.currentRow()
        if row < 0:
            return None
        return self.library_table.row_model.cell_data(row, 0, _PATH_ROLE)

    def _select_path(self, path: Path) -> None:
        for row in range(self.library_table.row_model.rowCount()):
            if self.library_table.row_model.cell_data(row, 0, _PATH_ROLE) == path:
                self.library_table.selectRow(row)
                return

    def _on_library_selected(self) -> None:
        has_selection = self._selected_path() is not None
        self.open_btn.setEnabled(has_selection)
        self.delete_btn.setEnabled(has_selection)
        self.prune_btn.setEnabled(has_selection)

    # -- open / close ------------------------------------------------------
    def _open_selected(self) -> None:
        path = self._selected_path()
        if path is None:
            self._set_status("Select a recording in the library first.", error=True)
            return
        self.open_recording(path)

    def open_recording(self, path: Path | str) -> bool:
        """Open one recording read-only and fill the viewer. Returns whether it opened.

        This is the page's only entry to a recording file, and it opens it in
        read-only mode: no write, no connect, no device contact. The identity
        check (header + segment table) is a bounded read that opens and closes
        its catalog inside this call — same thread, no connection kept; every
        unbounded read (viewer, trend, replay, export) opens its own catalog
        on the executor thread instead.
        """
        self._close_catalog()
        target = Path(path)
        try:
            with RecordingCatalog(target) as catalog:  # bounded: header + segments only
                segments = catalog.segments()
        except Exception as exc:  # a bad file says so; it never opens a second reader
            self._set_status(f"{target.name} could not be opened: {exc}", error=True)
            return False
        self._path = target
        self._segments = list(segments)
        self._settings.last_recording_path = str(target)
        self.segment_combo.blockSignals(True)
        self.segment_combo.clear()
        for segment in segments:
            self.segment_combo.addItem(f"#{segment.id} · {segment.name} · {segment.state}", segment.id)
        self.segment_combo.blockSignals(False)
        if not segments:
            self._segment_id = None
            self._set_status(f"{target.name} holds no segment.")
            self._clear_viewer()
            return True
        self.segment_combo.setCurrentIndex(0)
        self._segment_id = int(segments[0].id)
        self._set_status(f"Opened {target.name} ({len(segments)} segment(s)), read-only.")
        # Opening shows the stored rows; the replay controller is built lazily on
        # the first Play/Step so its (async) canvas reset can never race the
        # query read that fills the table here.
        self._reset_replay()
        self._load_rows()
        return True

    def _close_catalog(self) -> None:
        """Drop the open recording: stop the tick, release the replay, forget the file.

        There is no connection to close — reads open their own short-lived
        catalog on the executor thread — so this only releases page state.
        """
        self._replay_timer.stop()
        self._replay_playing = False
        self._replay_pending = None
        if self._replay is not None:
            self._replay.close()
            self._replay = None
        self._path = None
        self._segments = []
        self._segment_id = None

    def _on_segment_changed(self, _index: int) -> None:
        segment_id = self.segment_combo.currentData()
        if segment_id is None:
            return
        self._segment_id = int(segment_id)
        self._reset_replay()
        self._load_rows()

    def _reset_replay(self) -> None:
        """Forget the replay for the current segment (synchronous, no canvas touch).

        The controller is released and the controls reset, but the viewer table
        is left alone: it belongs to the query read that follows, and the replay
        takes the canvas over only when the operator presses Play or Step.
        """
        self._replay_timer.stop()
        self._replay_playing = False
        self._replay_pending = None
        self.play_btn.setText("Play")
        if self._replay is not None:
            self._replay.close()
            self._replay = None
        self.replay_label.setText("Replay: not started.")
        self.seek_slider.setRange(0, 0)

    def _clear_viewer(self) -> None:
        self.viewer_table.row_model.clear()
        self.rows_label.setText("")
        self.trend_chart.clear("Open a recording, then plot a node's stored values.")
        self.replay_label.setText("Replay: not started.")
        self.seek_slider.setRange(0, 0)

    # -- viewer rows -------------------------------------------------------
    def _load_rows(self) -> None:
        if self._path is None or self._segment_id is None:
            self._clear_viewer()
            return
        kind = self.kind_combo.currentText()
        node_filter = self.node_filter_edit.text().strip()
        path = self._path
        segment_id = self._segment_id

        def read() -> list[list[Cell]]:
            # The catalog is opened here, on the executor thread, and closed
            # before this call returns: a SQLite connection never crosses threads.
            with RecordingCatalog(path) as catalog:
                return _viewer_rows(catalog, segment_id, kind, node_filter)

        def done(rows: list[list[Cell]]) -> None:
            if self._closed:
                return
            self.viewer_table.row_model.set_rows(rows)
            dropped = self.viewer_table.row_model.dropped
            label = f"{self.viewer_table.row_model.rowCount()} row(s)"
            if dropped:
                label += f" · {dropped} dropped from view"
            self.rows_label.setText(label)

        self._runner.submit_call(
            read,
            on_done=done,
            on_error=lambda m: self._set_status(f"Read failed: {m}", error=True),
        )

    # -- trend -------------------------------------------------------------
    def _plot_trend(self) -> None:
        node = self.trend_node_edit.text().strip()
        if self._path is None or self._segment_id is None:
            self.trend_chart.clear("Open a recording first.")
            return
        if not node:
            self.trend_chart.clear("Enter a node id to trend.")
            return
        path = self._path
        segment_id = self._segment_id

        def read() -> Any:
            with RecordingCatalog(path) as catalog:
                return catalog.trend(segment_id, node)

        def done(series: Any) -> None:
            if self._closed:
                return
            self.trend_chart.set_series(series, title=node, message=f"No numeric values for {node}.")
            if series.skipped:
                self._set_status(f"{series.skipped} non-numeric value(s) were not plotted.")

        self._runner.submit_call(
            read,
            on_done=done,
            on_error=lambda m: self.trend_chart.clear(f"Trend failed: {m}"),
        )

    # -- replay ------------------------------------------------------------
    def _prepare_replay(self, then: str | None = None) -> None:
        """Build the replay controller off the GUI thread.

        ``then`` is an action the operator asked for before the controller
        existed ("play" or "step"); it runs the moment the timeline arrives,
        so a click is never silently swallowed by the async build.
        """
        self._replay_timer.stop()
        self._replay_playing = False
        self.play_btn.setText("Play")
        if self._replay is not None:
            self._replay.close()
            self._replay = None
        self._replay_pending = None
        if self._path is None or self._segment_id is None:
            self.replay_label.setText("Replay: not started.")
            self.seek_slider.setRange(0, 0)
            return
        node_filter = self.node_filter_edit.text().strip()
        nodes = (node_filter,) if node_filter else ()
        path = self._path
        segment_id = self._segment_id
        self._replay_pending = then

        def build() -> ReplayController:
            # The controller materialises its whole timeline in the constructor,
            # so it is built here, on the executor thread, with its own catalog;
            # afterwards it touches no SQLite at all.
            with RecordingCatalog(path) as catalog:
                return ReplayController(catalog, segment_id, node_ids=nodes)

        def done(controller: ReplayController) -> None:
            if self._closed or self._path != path or self._segment_id != segment_id:
                controller.close()  # a late result for a file we moved on from
                return
            self._replay = controller
            self._replay_pending = None
            timeline = controller.timeline()
            last_ms = timeline[-1].time_ms if timeline else 0
            self.seek_slider.setRange(0, max(0, int(last_ms)))
            self.seek_slider.setValue(0)
            # The build does not clear the viewer: the query rows stay until the
            # replay actually emits (see _start_playback / _step_once), so an
            # async build can never wipe a query read that landed after it.
            self.replay_label.setText(recording_replay_text(controller.status()))
            if then == "play":
                self._start_playback()
            elif then == "step":
                self._step_once()

        self._runner.submit_call(
            build,
            on_done=done,
            on_error=lambda m: self.replay_label.setText(f"Replay unavailable: {m}"),
        )

    def _start_playback(self) -> None:
        if self._replay is None:  # pragma: no cover - guarded by the callers
            return
        if self._replay.finished():
            self._replay.reset()
        if self._replay.status().emitted == 0:
            # The replay takes the canvas over from the query rows on its first emission.
            self._clear_canvas_for_replay()
        self._replay.play()
        self._last_tick_ms = time.monotonic() * 1000.0
        self._replay_timer.start()
        self._replay_playing = True
        self.play_btn.setText("Pause")
        self.replay_label.setText(recording_replay_text(self._replay.status()))

    def _step_once(self) -> None:
        if self._replay is None:  # pragma: no cover - guarded by the callers
            return
        self._replay_timer.stop()
        self._replay_playing = False
        self.play_btn.setText("Play")
        if self._replay.status().emitted == 0:
            self._clear_canvas_for_replay()
        item = self._replay.step()
        if item is not None:
            self._append_replay_item(item)
        self.seek_slider.blockSignals(True)
        self.seek_slider.setValue(int(self._replay.status().cursor_ms))
        self.seek_slider.blockSignals(False)
        self.replay_label.setText(recording_replay_text(self._replay.status()))

    def _toggle_play(self) -> None:
        if self._replay is None:
            if self._replay_pending == "play":  # already building for this click
                return
            self._prepare_replay(then="play")
            return
        if self._replay_playing:
            self._replay.pause()
            self._replay_timer.stop()
            self._replay_playing = False
            self.play_btn.setText("Play")
            self.replay_label.setText(recording_replay_text(self._replay.status()))
        else:
            self._start_playback()

    def _on_replay_tick(self) -> None:
        if self._replay is None:  # pragma: no cover - the timer stops with the controller
            self._replay_timer.stop()
            return
        now = time.monotonic() * 1000.0
        elapsed = max(0.0, now - self._last_tick_ms)
        self._last_tick_ms = now
        for item in self._replay.advance(elapsed):
            self._append_replay_item(item)
        self.seek_slider.blockSignals(True)
        self.seek_slider.setValue(int(self._replay.status().cursor_ms))
        self.seek_slider.blockSignals(False)
        self.replay_label.setText(recording_replay_text(self._replay.status()))
        if self._replay.finished():
            self._replay_timer.stop()
            self._replay_playing = False
            self.play_btn.setText("Play")

    def _clear_canvas_for_replay(self) -> None:
        """Hand the shared viewer table over to the replay, dropping the query rows."""
        self.viewer_table.row_model.clear()
        self.rows_label.setText("")

    def _append_replay_item(self, item: Any) -> None:
        row = item.row
        if item.kind == "value":
            self.viewer_table.row_model.append_row(
                [_mono(row.received_utc), _mono(row.node_id), Cell(text=row.value_text)]
            )
        else:
            self.viewer_table.row_model.append_row(
                [_mono(row.received_utc), _mono(row.event_type), Cell(text=row.message)]
            )

    def _step(self) -> None:
        if self._replay is None:
            if self._replay_pending == "step":  # already building for this click
                return
            self._prepare_replay(then="step")
            return
        self._step_once()

    def _rewind(self) -> None:
        if self._replay is None:
            return
        self._replay_timer.stop()
        self._replay_playing = False
        self.play_btn.setText("Play")
        owns_canvas = self._replay.status().emitted > 0
        self._replay.reset()
        if owns_canvas:
            self._clear_canvas_for_replay()
        self.seek_slider.setValue(0)
        self.replay_label.setText(recording_replay_text(self._replay.status()))

    def _on_speed_changed(self, value: float) -> None:
        if self._replay is not None:
            self._replay.set_speed(float(value))
            self.replay_label.setText(recording_replay_text(self._replay.status()))

    def _on_seek(self) -> None:
        if self._replay is None:
            return
        owns_canvas = self._replay.status().emitted > 0
        self._replay.seek(int(self.seek_slider.value()))
        if owns_canvas:
            self._clear_canvas_for_replay()
        self.replay_label.setText(recording_replay_text(self._replay.status()))

    # -- export ------------------------------------------------------------
    def _export(self, fmt: str) -> None:
        if self._path is None or self._segment_id is None:
            self._set_status("Open a recording before exporting.", error=True)
            return
        kind = self.kind_combo.currentText()
        if fmt == "csv" and kind not in _CSV_KINDS:
            self._set_status(
                "CSV export covers the Values and Events tables; use JSON for the others.", error=True
            )
            return
        suffix = ".json" if fmt == "json" else ".csv"
        start = self._settings.last_export_dir or str(self._path.parent)
        target, _selected = QFileDialog.getSaveFileName(
            self, "Export recording", str(Path(start) / f"recording{suffix}"), f"*{suffix}"
        )
        if not target:
            return
        path = self._path
        segment_id = self._segment_id
        node_filter = self.node_filter_edit.text().strip()
        nodes = (node_filter,) if node_filter else ()
        table = "value_sample" if kind == "Values" else "event_record"

        def work() -> Any:
            # The export opens its own read-only catalog on the executor thread.
            with RecordingCatalog(path) as catalog:
                if fmt == "json":
                    return export_recording_json(catalog, segment_id, target, node_ids=nodes)
                return export_recording_csv(catalog, segment_id, target, table=table, node_ids=nodes)

        def done(report: Any) -> None:
            if self._closed:
                return
            self._settings.last_export_dir = str(Path(target).parent)
            self._set_status(recording_export_text(report))

        self._runner.submit_call(
            work, on_done=done, on_error=lambda m: self._set_status(f"Export failed: {m}", error=True)
        )

    # -- retention ---------------------------------------------------------
    def _delete_segment(self) -> None:
        path = self._selected_path()
        if path is None or self._segment_id is None:
            self._set_status("Select a recording and a segment first.", error=True)
            return
        segment_id = self._segment_id

        def done(report: Any) -> None:
            if self._closed:
                return
            self._set_status(recording_retention_text(report))
            self._close_catalog()
            self._refresh_library()

        self._runner.submit_call(
            delete_segment,
            path,
            segment_id,
            on_done=done,
            on_error=lambda m: self._set_status(f"Delete refused: {m}", error=True),
        )

    def _prune(self) -> None:
        path = self._selected_path()
        if path is None:
            self._set_status("Select a recording first.", error=True)
            return
        settings = self._settings
        enabled = bool(settings.recording_prune_enabled)
        days = int(settings.recording_max_age_days)
        budget = int(settings.recording_max_total_megabytes)

        def done(report: Any) -> None:
            if self._closed:
                return
            self._set_status(recording_retention_text(report))
            self._close_catalog()
            self._refresh_library()

        self._runner.submit_call(
            prune,
            path,
            enabled=enabled,
            max_age_days=days,
            max_total_megabytes=budget,
            on_done=done,
            on_error=lambda m: self._set_status(f"Retention failed: {m}", error=True),
        )

    # -- lifecycle ---------------------------------------------------------
    def shutdown(self) -> None:
        """Close the read-only connection and stop the replay tick. Contacts no device."""
        self._closed = True
        self._replay_timer.stop()
        self._close_catalog()


# ---------------------------------------------------------------------------
# Pure helpers (catalog/file -> display cells; no widget touched)
# ---------------------------------------------------------------------------
def _mono(text: str) -> Cell:
    return Cell(text=text, font=mono_font())


def _library_row(path: Path) -> list[Cell] | None:
    """One library row for a recording file, or ``None`` when it cannot be read."""
    try:
        with RecordingCatalog(path) as catalog:
            segments = catalog.segments()
            if not segments:
                return None
            newest = segments[-1]
            values = sum(segment.samples_written for segment in segments)
            events = sum(segment.events_written for segment in segments)
            dropped = sum(segment.dropped_total for segment in segments)
            state = ", ".join(sorted({segment.state for segment in segments}))
    except Exception:
        return None
    name = Cell(text=path.name, tooltip=str(path))
    name.data[_PATH_ROLE] = path
    return [
        name,
        Cell(text=newest.name),
        Cell(text=newest.session_name),
        Cell(text=newest.endpoint_url),
        _mono(newest.started_utc),
        Cell(text=state),
        _mono(str(values)),
        _mono(str(events)),
        _mono(str(dropped)),
    ]


def _viewer_rows(
    catalog: RecordingCatalog, segment_id: int, kind: str, node_filter: str
) -> list[list[Cell]]:
    """Read one viewer table from an open catalog as display cells."""
    nodes = (node_filter,) if node_filter else ()
    limit = DEFAULT_RECORDING_QUERY_ROWS
    if kind == "Values":
        return [
            [_mono(r.received_utc), _mono(r.node_id), _mono(r.status), Cell(text=r.value_text)]
            for r in catalog.samples(segment_id, node_ids=nodes, limit=limit)
        ]
    if kind == "Events":
        return [
            [_mono(r.received_utc), _mono(r.event_type), _mono(r.source_node), Cell(text=r.message)]
            for r in catalog.events(segment_id, limit=limit)
        ]
    if kind == "Connections":
        return [
            [_mono(r.observed_utc), _mono(r.state), _mono(r.previous_state or ""), Cell(text=r.detail)]
            for r in catalog.connections(segment_id, limit=limit)
        ]
    if kind == "Audits":
        return [
            [_mono(r.requested_utc), _mono(r.kind), _mono(r.operation), _mono(r.outcome), Cell(text=r.target)]
            for r in catalog.audits(segment_id, limit=limit)
        ]
    return [
        [_mono(r.detected_utc), _mono(r.kind), _mono(str(r.dropped_count)), Cell(text=r.reason)]
        for r in catalog.gaps(segment_id, limit=limit)
    ]


__all__ = ["RecordingsTab", "VIEW_KINDS"]
