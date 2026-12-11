"""The Log dock: the application's own log records, redacted at the source.

The dock subscribes to the :class:`~opcua_workbench.logging_setup.LogBus`, which
already redacts every secret before a record leaves the logging system, so this
widget never sees a password even in principle. It is a view only: it never
configures logging and never writes to a file (export arrives with the Reports
phase).
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...logging_setup import get_log_bus
from ..theme import mono_font

_logger = logging.getLogger(__name__)

_LEVEL_NAMES = {
    logging.DEBUG: "DBG",
    logging.INFO: "INF",
    logging.WARNING: "WRN",
    logging.ERROR: "ERR",
    logging.CRITICAL: "CRT",
}


class LogPanel(QWidget):
    """Bounded, append-only view of the LogBus."""

    def __init__(self, parent: QWidget | None = None, capacity: int = 2000) -> None:
        super().__init__(parent)
        self._capacity = capacity
        self._unsubscribers: list = []
        self._pending: list[str] = []
        self._build_ui()
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(150)
        self._flush_timer.timeout.connect(self._flush)
        self._flush_timer.start()
        self._attach()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        bar = QHBoxLayout()
        self.count_label = QLabel("0 lines")
        self.count_label.setObjectName("hintLabel")
        bar.addWidget(self.count_label)
        bar.addStretch(1)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(self._on_pause_toggled)
        bar.addWidget(self.pause_btn)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self._on_clear)
        bar.addWidget(self.clear_btn)
        layout.addLayout(bar)

        self.view = QPlainTextEdit()
        self.view.setObjectName("console")
        self.view.setReadOnly(True)
        self.view.setFont(mono_font())
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        layout.addWidget(self.view, 1)

        # Replay what the bus already holds (startup messages before the dock existed).
        for line in get_log_bus().snapshot():
            self._append(line)

    def _attach(self) -> None:
        bus = get_log_bus()
        self._unsubscribers.append(bus.subscribe(self._on_record))

    def _on_record(self, levelno: int, name: str, message: str) -> None:
        level = _LEVEL_NAMES.get(levelno, "???")
        self._pending.append(f"{level} {name}: {message}")

    def _flush(self) -> None:
        if not self._pending:
            return
        batch, self._pending = self._pending, []
        for line in batch:
            self._append(line)

    def _append(self, line: str) -> None:
        if self.pause_btn.isChecked():
            return
        self.view.appendPlainText(line)
        while self.view.blockCount() > self._capacity:
            cursor = self.view.textCursor()
            cursor.movePosition(cursor.MoveOperation.StartOfBlock)
            cursor.select(cursor.SelectionType.LineUnderCursor)
            cursor.removeSelectedText()
            cursor.deleteChar()  # the newline left behind
        self.count_label.setText(f"{self.view.blockCount()} lines")

    def _on_pause_toggled(self, paused: bool) -> None:
        self.pause_btn.setText("Resume" if paused else "Pause")

    def _on_clear(self) -> None:
        self.view.clear()
        self._pending.clear()
        self.count_label.setText("0 lines")

    def shutdown(self) -> None:
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        self._flush_timer.stop()


class LogDock(QDockWidget):
    """Dock wrapper for the log panel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Log", parent)
        self.setObjectName("logDock")
        self.setAllowedAreas(Qt.BottomDockWidgetArea | Qt.TopDockWidgetArea)
        self.panel = LogPanel(self)
        self.setWidget(self.panel)

    def shutdown(self) -> None:
        self.panel.shutdown()
