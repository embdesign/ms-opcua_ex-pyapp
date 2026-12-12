"""Application entry point.

Startup order matters:

1. load settings and configure logging (with redaction) first,
2. create the ``QApplication`` and apply the theme,
3. start the asyncio worker thread,
4. build the window (whose pages get their services from the composition root),
5. on exit, cancel UI work, release the session *inside* the loop,
   then stop the loop and join the thread.
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from .. import __version__
from ..config import AppSettings, TrustStore
from ..logging_setup import setup_logging
from ..session import open_session_context
from .async_runner import AsyncRunner
from .main_window import MainWindow
from .theme import ACCENT, apply_theme

_logger = logging.getLogger(__name__)


def _build_icon() -> QIcon:
    """Generate the window icon so the application needs no asset files."""
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(ACCENT))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(2, 2, size - 4, size - 4, 14, 14)
        painter.setPen(QColor("#ffffff"))
        font = QFont()
        font.setPointSize(22)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), Qt.AlignCenter, "WB")
    finally:
        painter.end()
    return QIcon(pixmap)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv if argv is None else argv)

    settings = AppSettings.load()
    setup_logging(settings.log_level)
    _logger.info("Starting OPC UA Workbench %s", __version__)

    app = QApplication(args)
    app.setApplicationName("OPC UA Workbench")
    app.setApplicationDisplayName(f"OPC UA Workbench {__version__}")
    app.setOrganizationName("opcua-workbench")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(_build_icon())
    apply_theme(app, settings.theme)

    runner = AsyncRunner()
    runner.start()

    # One runner (one asyncio loop) and one trust store shared by all sessions.
    trust_store = TrustStore()
    context = open_session_context(trust_store)
    window = MainWindow(runner, context.service, settings, trust_store=trust_store)
    window.show()

    try:
        return app.exec()
    finally:
        window.shutdown()
        # Every recorder is flushed while the worker loop is still alive: the
        # final batch commits and the WAL checkpoints before anything else is
        # released. A recorder that will not drain names itself (partial), it
        # never hangs the exit.
        for recorder in window.recordings:
            try:
                recorder.close(timeout=5.0, reason="shutdown")
            except Exception as exc:  # noqa: BLE001 - best effort on exit
                _logger.warning("Closing a recording on exit reported: %s", exc)
        # Every session the window opened is released inside the loop — a leaked
        # live client produces the interpreter-exit abort PySide6 is known for.
        for service in list(window.services):
            try:
                runner.run_until_complete(service.shutdown, timeout=6.0)
            except Exception as exc:  # pragma: no cover - best effort on exit
                _logger.warning("Closing an OPC UA session on exit reported: %s", exc)
        runner.stop()
        # Destroy the widget tree before Python finalizes. PySide6 aborts in GC
        # ("bool_dealloc ... refcount error in a C extension") when live widgets are
        # still around during interpreter shutdown.
        window.close()
        window.deleteLater()
        app.processEvents()
        _logger.info("OPC UA Workbench stopped")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
