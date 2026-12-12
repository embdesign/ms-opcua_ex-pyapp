"""The per-session **Recording** page: start, watch, trend and export one recording.

A recording is owned by the session's :class:`~opcua_workbench.recording.RecordingStore`,
which the composition root built and the capture tap feeds on the asyncio thread.
This page only *drives and displays* that store: it starts and stops the writer,
shows the rows that reached the database, plots one node's stored values, and
exports a segment. It never builds a client, never subscribes, and never reads a
device — the values it shows are the ones the tap already stored.

Honesty rules this page is responsible for:

* the status line names the drop counter and the gap count (a dropped row is
  never silent) — :func:`~opcua_workbench.operator_text.recording_gap_notice`;
* the page states plainly that a recording is best-effort, not lossless, not
  power-loss durable, not encrypted, not a historian
  (:data:`~opcua_workbench.operator_text.RECORDING_NO_LOSSLESS_CLAIM`);
* every table is a bounded :class:`~opcua_workbench.gui.models_table.ModelTable`
  whose dropped counter is reported, never reset behind the operator's back.

The page is deliberately **not** in the workspace's ``_session_pages``: a
disconnect must not stop a recording, so the connection-state fan-out never
touches it. Only the session/window shutdown stops its refresh timer.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...config import AppSettings
from ...defaults import (
    DEFAULT_RECORDING_KEEP_ROWS,
    DEFAULT_RECORDING_QUERY_ROWS,
    MAX_RECORDING_KEEP_ROWS,
    MIN_KEEP_ROWS,
)
from ...operator_text import (
    RECORDING_NO_LOSSLESS_CLAIM,
    recording_export_text,
    recording_gap_notice,
    recording_started_text,
    recording_status_text,
    recording_stopped_text,
)
from ...recording import RecordingCatalog, RecordingStore, export_recording_csv, export_recording_json
from ..async_runner import AsyncRunner
from ..models_table import Cell, ModelTable
from ..selection_marker import SelectionMarker
from ..tab_notice import OptionsRow, TabNotice
from ..theme import mono_font
from ..trend_chart import TrendChart

_logger = logging.getLogger(__name__)

#: The tables the page can show, in selector order. Each maps to a catalog reader.
KIND_SAMPLES = "Values"
KIND_EVENTS = "Events"
KIND_CONNECTIONS = "Connections"
KIND_AUDITS = "Audits"
KIND_GAPS = "Gaps"
TABLE_KINDS = (KIND_SAMPLES, KIND_EVENTS, KIND_CONNECTIONS, KIND_AUDITS, KIND_GAPS)

#: How often the running page re-reads the store's status and the visible table.
_REFRESH_INTERVAL_MS = 1_000
_MIN_REFRESH_INTERVAL_MS = 200
_MAX_REFRESH_INTERVAL_MS = 30_000


class RecordingTab(QWidget):
    """Drive and display one session's recording writer."""

    def __init__(
        self,
        runner: AsyncRunner,
        settings: AppSettings,
        recording: RecordingStore | None,
        parent: QWidget | None = None,
        *,
        selection_provider: Callable[[], str | None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._settings = settings
        self._recording = recording
        self._selection_provider = selection_provider
        self._closed = False
        self._tasks: dict[str, Any] = {}
        #: The segment currently shown (the store's, while recording).
        self._segment_id: int | None = None
        #: The rows the last refresh loaded, kept for the trend/export node list.
        self._node_ids: list[str] = []

        self._build_ui()

        self._timer = QTimer(self)
        self._timer.setInterval(_REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self._on_tick)

        self._reflect_store()

    # -- construction ------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        title = QLabel("Recording")
        title.setObjectName("sectionTitle")
        outer.addWidget(title)
        outer.addWidget(
            TabNotice(
                "Record this session's values, events, connection changes and operation audits to a file.",
                "The capture tap stores notifications on the asyncio thread before they reach the "
                "pages, so a recording keeps the full value and event fields even where a page "
                "truncates them. " + RECORDING_NO_LOSSLESS_CLAIM,
            )
        )

        # -- control row ---------------------------------------------------
        control = QHBoxLayout()
        control.setSpacing(8)
        control.addWidget(QLabel("Name"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("optional recording name")
        self.name_edit.setAccessibleName("Recording name")
        self.name_edit.setMaximumWidth(240)
        control.addWidget(self.name_edit, 1)
        self.start_btn = QPushButton("Start")
        self.start_btn.setAccessibleName("Start recording")
        self.start_btn.clicked.connect(self._on_start)
        control.addWidget(self.start_btn)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setAccessibleName("Stop recording")
        self.stop_btn.clicked.connect(self._on_stop)
        control.addWidget(self.stop_btn)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setAccessibleName("Refresh recording view")
        self.refresh_btn.clicked.connect(self._refresh)
        control.addWidget(self.refresh_btn)
        outer.addLayout(control)

        self.status_label = QLabel("No recording is running.")
        self.status_label.setObjectName("hintLabel")
        self.status_label.setAccessibleName("Recording status")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)

        # -- secondary options (never shape a request silently) ------------
        self.options = OptionsRow("Recording options", self)
        self.options.add_widget(QLabel("Keep rows"))
        self.keep_spin = QSpinBox()
        self.keep_spin.setRange(MIN_KEEP_ROWS, MAX_RECORDING_KEEP_ROWS)
        self.keep_spin.setValue(DEFAULT_RECORDING_KEEP_ROWS)
        self.keep_spin.setAccessibleName("Recording preview keep rows")
        self.keep_spin.valueChanged.connect(self._on_keep_rows_changed)
        self.options.add_widget(self.keep_spin)
        self.options.add_widget(QLabel("Refresh (ms)"))
        self.refresh_spin = QSpinBox()
        self.refresh_spin.setRange(_MIN_REFRESH_INTERVAL_MS, _MAX_REFRESH_INTERVAL_MS)
        self.refresh_spin.setValue(_REFRESH_INTERVAL_MS)
        self.refresh_spin.setSingleStep(250)
        self.refresh_spin.setAccessibleName("Recording refresh interval (ms)")
        self.refresh_spin.valueChanged.connect(self._on_refresh_interval_changed)
        self.options.add_widget(self.refresh_spin)
        self.options.add_widget(QLabel("Node filter"))
        self.node_filter_edit = QLineEdit()
        self.node_filter_edit.setPlaceholderText("e.g. ns=2;s=Temperature (empty = all)")
        self.node_filter_edit.setAccessibleName("Recording node filter")
        self.node_filter_edit.textChanged.connect(lambda _text: (self._update_options_summary(), self._refresh()))
        self.options.add_widget(self.node_filter_edit, 1)
        self.options.add_stretch()
        outer.addWidget(self.options.widget)
        outer.addWidget(self.options.toggle)
        self._update_options_summary()

        # -- table selector + table ---------------------------------------
        table_row = QHBoxLayout()
        table_row.setSpacing(8)
        table_row.addWidget(QLabel("Show"))
        self.kind_combo = QComboBox()
        self.kind_combo.addItems(TABLE_KINDS)
        self.kind_combo.setAccessibleName("Recording table kind")
        self.kind_combo.currentTextChanged.connect(lambda _text: self._refresh())
        table_row.addWidget(self.kind_combo)
        table_row.addStretch(1)
        self.rows_label = QLabel("")
        self.rows_label.setAccessibleName("Recording row count")
        table_row.addWidget(self.rows_label)
        outer.addLayout(table_row)

        self.table = ModelTable(
            ("Time", "Node", "Value"),
            max_rows=DEFAULT_RECORDING_KEEP_ROWS,
            mono_columns=(0, 1, 2),
            accessible_name="Table: recording rows",
        )
        outer.addWidget(self.table, 1)

        # -- trend + export ------------------------------------------------
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.trend_node_edit = QLineEdit()
        self.trend_node_edit.setPlaceholderText("node id to trend")
        self.trend_node_edit.setAccessibleName("Recording trend node")
        self.trend_node_edit.setMaximumWidth(220)
        bottom.addWidget(self.trend_node_edit)
        self.use_selection_btn = QPushButton("Use selection")
        self.use_selection_btn.setAccessibleName("Use browser selection for trend")
        self.use_selection_btn.clicked.connect(self._use_selection)
        bottom.addWidget(self.use_selection_btn)
        self.trend_marker = SelectionMarker(self.trend_node_edit, self._browser_selection)
        bottom.addWidget(self.trend_marker)
        self.plot_btn = QPushButton("Plot trend")
        self.plot_btn.setAccessibleName("Plot recording trend")
        self.plot_btn.clicked.connect(self._plot_trend)
        bottom.addWidget(self.plot_btn)
        bottom.addStretch(1)
        self.export_json_btn = QPushButton("Export JSON…")
        self.export_json_btn.setAccessibleName("Export recording as JSON")
        self.export_json_btn.clicked.connect(self._export_json)
        bottom.addWidget(self.export_json_btn)
        self.export_csv_btn = QPushButton("Export CSV…")
        self.export_csv_btn.setAccessibleName("Export recording as CSV")
        self.export_csv_btn.clicked.connect(self._export_csv)
        bottom.addWidget(self.export_csv_btn)
        outer.addLayout(bottom)

        self.trend_chart = TrendChart()
        self.trend_chart.setAccessibleName("Recording trend chart")
        self.trend_chart.clear("Select a node and plot its recorded values.")
        chart_box = QGroupBox("Trend (stored values)")
        chart_layout = QVBoxLayout(chart_box)
        chart_layout.addWidget(self.trend_chart)
        outer.addWidget(chart_box)

    # -- state helpers -----------------------------------------------------
    @property
    def recording(self) -> RecordingStore | None:
        return self._recording

    def _browser_selection(self) -> str | None:
        return self._selection_provider() if self._selection_provider is not None else None

    def _use_selection(self) -> None:
        node = self._browser_selection()
        if node:
            self.trend_node_edit.setText(node)

    def _set_status(self, message: str, *, error: bool = False) -> None:
        self.status_label.setText(("⚠ " if error else "") + message)
        self.status_label.setObjectName("errorLabel" if error else "hintLabel")
        style = self.status_label.style()
        style.unpolish(self.status_label)
        style.polish(self.status_label)

    def _status_with_gaps(self, status: Any) -> str:
        """The running status line; a dropped row is never silent.

        The store's own counts come from :func:`recording_status_text`; the
        gap notice names the drop counter again and points at the Gaps table
        so the operator knows where the evidence lives.
        """
        text = recording_status_text(status)
        notice = recording_gap_notice(status.dropped_total, status.gap_count)
        return f"{text} · {notice}" if notice else text

    # -- options summary (a hidden row must name what it hides) ------------
    def _update_options_summary(self) -> None:
        parts: list[str] = []
        if self.keep_spin.value() != DEFAULT_RECORDING_KEEP_ROWS:
            parts.append(f"keep {self.keep_spin.value()}")
        if self.refresh_spin.value() != _REFRESH_INTERVAL_MS:
            parts.append(f"refresh {self.refresh_spin.value()} ms")
        if self.node_filter_edit.text().strip():
            parts.append(f"filter {self.node_filter_edit.text().strip()}")
        self.options.set_active(", ".join(parts))

    def _on_keep_rows_changed(self, value: int) -> None:
        self.table.row_model.set_max_rows(int(value))
        self._update_options_summary()

    def _on_refresh_interval_changed(self, value: int) -> None:
        self._timer.setInterval(int(value))
        self._update_options_summary()

    # -- lifecycle of the visible page -------------------------------------
    def set_connected(self, connected: bool, info: Any = None) -> None:
        """The page follows the store, not the link: a disconnect never stops recording.

        Kept for the workspace's page protocol; deliberately does nothing to the
        recording. The store keeps running whether or not the session is connected.
        """
        return None

    # -- start / stop ------------------------------------------------------
    def start_recording(self) -> None:
        """Start the session's recording (the page's Start button and the command)."""
        self._on_start()

    def stop_recording(self) -> None:
        """Flush and close the session's recording (the Stop button and the command)."""
        self._on_stop()

    def _on_start(self) -> None:
        if self._recording is None:  # pragma: no cover - composition root always provides one
            self._set_status("Recording is not available for this session.", error=True)
            return
        if self._recording.is_active():
            self._set_status("A recording is already running; stop it before starting a new one.", error=True)
            return
        name = self.name_edit.text().strip()
        endpoint = self._settings.last_endpoint
        config = {"endpoint": endpoint}
        store = self._recording
        # Creating the database is blocking file work: it runs on the executor.
        self.start_btn.setEnabled(False)
        self._submit(
            lambda: (store.start(name=name, config=config), store.status()),
            on_done=self._on_started,
            on_error=self._on_start_error,
        )

    def _on_started(self, result: tuple[Any, Any]) -> None:
        if self._closed:
            return
        segment, _status = result
        self._segment_id = segment.id
        self._set_status(
            recording_started_text(
                self._recording.path if self._recording is not None else "",
                endpoint=self._settings.last_endpoint,
                name=self.name_edit.text().strip(),
            )
        )
        self._reflect_store()
        self._refresh()

    def _on_start_error(self, message: str) -> None:
        if self._closed:
            return
        self._set_status(f"Recording could not start: {message}", error=True)
        self._reflect_store()

    def _on_stop(self) -> None:
        if self._recording is None or not self._recording.is_active():
            self._set_status("No recording is running.")
            self._reflect_store()
            return
        self._timer.stop()
        self.stop_btn.setEnabled(False)
        store = self._recording
        # The flush is blocking by design; run it off the GUI thread.
        self._submit(lambda: (store.close(timeout=5.0, reason="operator"), store.status()), on_done=self._on_closed)

    def _on_closed(self, result: tuple[Any, Any]) -> None:
        if self._closed:
            return
        _segment, status = result
        self._set_status(recording_stopped_text(status))
        self._reflect_store()
        self._refresh()

    # -- refresh -----------------------------------------------------------
    def _on_tick(self) -> None:
        if self._recording is not None and self._recording.is_active():
            self._refresh()

    def _refresh(self) -> None:
        """Re-read the store's status and the visible table off the GUI thread.

        ``status()`` and the catalog reads open SQLite connections, so the whole
        read runs on the runner's executor; the widget is only touched in the
        callback.
        """
        if self._recording is None:
            return
        store = self._recording
        kind = self.kind_combo.currentText()
        node_filter = self.node_filter_edit.text().strip()
        limit = min(self.keep_spin.value(), DEFAULT_RECORDING_QUERY_ROWS)

        def read() -> tuple[Any, list[list[Cell]] | None, list[str]]:
            status = store.status()
            if status.segment_id is None:
                return status, None, []
            with RecordingCatalog(status.path) as catalog:
                rows, node_ids = _build_rows(catalog, status.segment_id, kind, node_filter, limit)
            return status, rows, node_ids

        self._submit(read, on_done=self._on_refresh_result, on_error=self._on_read_error)

    def _on_refresh_result(self, result: tuple[Any, list[list[Cell]] | None, list[str]]) -> None:
        if self._closed:
            return
        status, rows, node_ids = result
        if status.segment_id is None or rows is None:
            self._set_status("No recording is running.")
            self._clear_table()
            self._reflect_store()
            return
        self._segment_id = status.segment_id
        if status.active and self._recording is not None and self._recording.is_active():
            # Only a *still running* recording drives the status line. A refresh
            # captured before the stop must never overwrite the honest
            # "closed / partial" sentence the stop path wrote.
            self._set_status(self._status_with_gaps(status))
        self._node_ids = node_ids
        self.table.row_model.set_rows(rows)
        dropped = self.table.row_model.dropped
        label = f"{self.table.row_model.rowCount()} row(s)"
        if dropped:
            label += f" · {dropped} dropped from view"
        self.rows_label.setText(label)

    def _on_read_error(self, message: str) -> None:
        if self._closed:
            return
        self._set_status(f"Recording could not be read: {message}", error=True)

    def _clear_table(self) -> None:
        self.table.row_model.clear()
        self.rows_label.setText("")
        self._node_ids = []

    # -- trend -------------------------------------------------------------
    def _plot_trend(self) -> None:
        node = self.trend_node_edit.text().strip()
        if not node:
            self.trend_chart.clear("Enter a node id to trend.")
            return
        if self._recording is None or self._segment_id is None:
            self.trend_chart.clear("Start or open a recording to plot a trend.")
            return
        path = self._recording.path
        segment_id = self._segment_id

        def read() -> Any:
            with RecordingCatalog(path) as catalog:
                return catalog.trend(segment_id, node)

        self._submit(read, on_done=self._on_trend, on_error=self._on_trend_error)

    def _on_trend(self, series: Any) -> None:
        if self._closed:
            return
        node = self.trend_node_edit.text().strip()
        note = ""
        if series.skipped:
            note = f"{series.skipped} non-numeric value(s) skipped."
        self.trend_chart.set_series(series, title=node, message=f"No numeric values for {node}.")
        if note:
            self._set_status(note)

    def _on_trend_error(self, message: str) -> None:
        if self._closed:
            return
        self.trend_chart.clear(f"Trend failed: {message}")

    # -- export ------------------------------------------------------------
    def _export_json(self) -> None:
        self._export("json")

    def _export_csv(self) -> None:
        self._export("csv")

    def _export(self, fmt: str) -> None:
        if self._recording is None or self._segment_id is None:
            self._set_status("Start or open a recording before exporting.", error=True)
            return
        suffix = ".json" if fmt == "json" else ".csv"
        start = self._settings.last_export_dir or str(Path(self._recording.path).parent)
        target, _selected = QFileDialog.getSaveFileName(
            self, "Export recording", str(Path(start) / f"recording{suffix}"), f"*{suffix}"
        )
        if not target:
            return
        kind = self.kind_combo.currentText()
        if fmt == "csv" and kind not in (KIND_SAMPLES, KIND_EVENTS):
            self._set_status(
                "CSV export covers the Values and Events tables; use JSON for the others.", error=True
            )
            return
        path = self._recording.path
        segment_id = self._segment_id
        node_filter = self.node_filter_edit.text().strip()
        nodes = (node_filter,) if node_filter else ()

        def work() -> Any:
            with RecordingCatalog(path) as catalog:
                if fmt == "json":
                    return export_recording_json(catalog, segment_id, target, node_ids=nodes)
                return export_recording_csv(
                    catalog, segment_id, target, table=_csv_table(kind), node_ids=nodes
                )

        def done(report: Any) -> None:
            if self._closed:
                return
            self._settings.last_export_dir = str(Path(target).parent)
            self._set_status(recording_export_text(report))

        self._submit(work, on_done=done, on_error=lambda m: self._set_status(f"Export failed: {m}", error=True))

    # -- store reflection --------------------------------------------------
    def _reflect_store(self) -> None:
        active = bool(self._recording is not None and self._recording.is_active())
        self.start_btn.setEnabled(not active)
        self.stop_btn.setEnabled(active)
        self.name_edit.setEnabled(not active)
        if active:
            self._timer.start()
        else:
            self._timer.stop()

    # -- background work ---------------------------------------------------
    def _submit(self, function: Callable[[], Any], *, on_done: Callable[[Any], None], on_error: Callable[[str], None] | None = None) -> None:
        key = self._runner.new_key()

        def done(result: Any) -> None:
            self._tasks.pop(key, None)
            if not self._closed and on_done is not None:
                on_done(result)

        def failed(message: str) -> None:
            self._tasks.pop(key, None)
            if not self._closed and on_error is not None:
                on_error(message)

        handle = self._runner.submit_call(function, on_done=done, on_error=failed)
        self._tasks[key] = handle

    def shutdown(self) -> None:
        """Stop the refresh timer and drop in-flight reads. Never stops the store."""
        self._closed = True
        self._timer.stop()
        for handle in list(self._tasks.values()):
            handle.cancel()
        self._tasks.clear()


# ---------------------------------------------------------------------------
# Row builders (pure: catalog -> display cells; no widget touched)
# ---------------------------------------------------------------------------
def _mono(text: str) -> Cell:
    return Cell(text=text, font=mono_font())


def _build_rows(
    catalog: RecordingCatalog, segment_id: int, kind: str, node_filter: str, limit: int
) -> tuple[list[list[Cell]], list[str]]:
    """Read one table's rows from a read-only catalog as display cells."""
    nodes = (node_filter,) if node_filter else ()
    if kind == KIND_SAMPLES:
        rows = catalog.samples(segment_id, node_ids=nodes, limit=limit)
        cells = [[_mono(r.received_utc), _mono(r.node_id), _mono(r.status), Cell(text=r.value_text)] for r in rows]
        return cells, sorted({r.node_id for r in rows})
    if kind == KIND_EVENTS:
        rows = catalog.events(segment_id, limit=limit)
        cells = [[_mono(r.received_utc), _mono(r.event_type), _mono(r.source_node), Cell(text=r.message)] for r in rows]
        return cells, sorted({r.source_node for r in rows if r.source_node})
    if kind == KIND_CONNECTIONS:
        rows = catalog.connections(segment_id, limit=limit)
        return [[_mono(r.observed_utc), _mono(r.state), _mono(r.previous_state or ""), Cell(text=r.detail)] for r in rows], []
    if kind == KIND_AUDITS:
        rows = catalog.audits(segment_id, limit=limit)
        return (
            [[_mono(r.requested_utc), _mono(r.kind), _mono(r.operation), _mono(r.outcome), Cell(text=r.target)] for r in rows],
            [],
        )
    rows = catalog.gaps(segment_id, limit=limit)
    return (
        [[_mono(r.detected_utc), _mono(r.kind), _mono(str(r.dropped_count)), Cell(text=r.reason)] for r in rows],
        [],
    )


def _csv_table(kind: str) -> str:
    return {
        KIND_SAMPLES: "value_sample",
        KIND_EVENTS: "event_record",
        KIND_CONNECTIONS: "connection_record",
        KIND_AUDITS: "audit_record",
        KIND_GAPS: "gap_record",
    }.get(kind, "value_sample")


__all__ = ["RecordingTab", "TABLE_KINDS"]
