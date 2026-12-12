"""GUI entry point.

Startup order: settings and logging first (so redaction is active), then the
``QApplication`` and theme, then the asyncio worker, then the window. Shutdown
reverses it: pages, sessions on the worker loop, then the loop itself, then the
widget tree — PySide6 aborts in finalisation if live widgets remain.
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication

from .. import __version__
from ..config import AppSettings, TrustStore
from ..defaults import SYSTEM_THEME
from ..errors import WorkbenchError
from ..layouts import LayoutStore
from ..logging_setup import setup_logging
from .async_runner import AsyncRunner
from .session_manager import SessionManager
from .shell import WorkbenchWindow
from .theme import apply_theme

_logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv if argv is None else argv)
    if "--version" in args:
        print(__version__)
        return 0
    self_check = "--self-check" in args

    try:
        settings = AppSettings.load()
    except WorkbenchError as exc:
        # Settings are a machine-local convenience; a newer/corrupt file must not
        # prevent the application from starting, but the refusal is logged.
        _logger.warning("Using default settings: %s", exc)
        settings = AppSettings()
    log_bus = setup_logging(settings.log_level)
    _logger.info("Starting OPC UA Workbench %s", __version__)

    # Only the program name goes to Qt; our own flags are not Qt options.
    app = QApplication([args[0]] if args else [])
    app.setApplicationName("OPC UA Workbench")
    app.setApplicationDisplayName(f"OPC UA Workbench {__version__}")
    app.setOrganizationName("opcua-workbench")
    app.setApplicationVersion(__version__)
    apply_theme(app, settings.theme)
    if settings.theme == SYSTEM_THEME:
        # Follow the OS palette while the application runs, not only at startup.
        app.styleHints().colorSchemeChanged.connect(lambda _scheme: apply_theme(app, SYSTEM_THEME))

    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore())
    layouts = LayoutStore()
    window = WorkbenchWindow(
        runner=runner,
        manager=manager,
        settings=settings,
        layouts=layouts,
        log_bus=log_bus,
    )
    window.show()
    if self_check:
        # Start, prove the window builds, and exit through the normal shutdown path.
        from PySide6.QtCore import QTimer

        QTimer.singleShot(0, app.quit)

    try:
        return app.exec()
    finally:
        window.shutdown()
        manager.shutdown()
        runner.stop()
        window.close()
        window.deleteLater()
        app.processEvents()
        _logger.info("OPC UA Workbench stopped")
