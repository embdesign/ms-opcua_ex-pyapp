"""The workbench window shell.

Layout model (the Phase 1 shape of the docking workbench):

* a VS Code-like **activity bar** on the left switches the central page;
* the central area holds the pages (Connection, Address space);
* the **Inspector** and **Log** are real ``QDockWidget``s, floatable and
  closable, so the operator can rearrange them;
* the status bar shows the session state.

The window owns no OPC UA state: the service lives in the composition root and
the pages talk to it through the shared runner. Hiding a dock or switching a
page never touches the session — that is an explicit test.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import AppSettings
from ..models import ConnectionInfo
from .async_runner import AsyncRunner
from .tabs.browser_tab import BrowserPage
from .tabs.connection_tab import ConnectionPage
from .tabs.inspector_tab import InspectorDock
from .tabs.log_tab import LogDock
from .theme import THEME_MODES, apply_theme

_logger = logging.getLogger(__name__)

#: (page id, button glyph, tooltip) in activity-bar order. Glyphs are text so
#: the app needs no icon assets; the tooltip carries the name.
_PAGES = (
    ("connection", "⚭", "Connection"),
    ("browser", "🗂", "Address space"),
)


class MainWindow(QMainWindow):
    """The workbench window: activity bar + page stack + docks."""

    def __init__(
        self,
        runner: AsyncRunner,
        service,
        settings: AppSettings,
        trust_store=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._service = service
        self._settings = settings
        self.setWindowTitle(f"OPC UA Workbench {__version__}")
        self.setMinimumSize(900, 600)
        self.resize(*self._initial_window_size())

        self.connection_page = ConnectionPage(runner, service, settings, self)
        self.browser_page = BrowserPage(runner, service, self)
        self.inspector_dock = InspectorDock(runner, service, self)
        self.log_dock = LogDock(self)

        self._build_ui()
        self._build_menus()
        self._wire()
        self._show_page("connection")

    # -- construction ------------------------------------------------------
    def _initial_window_size(self) -> tuple[int, int]:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            screen = app.primaryScreen()
            if screen is not None:
                available = screen.availableGeometry()
                return (min(1280, available.width() - 80), min(800, available.height() - 80))
        return (1280, 800)

    def _build_ui(self) -> None:
        central = QWidget(self)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Activity bar.
        bar = QFrame(central)
        bar.setObjectName("activityBar")
        bar.setFixedWidth(48)
        bar_layout = QVBoxLayout(bar)
        bar_layout.setContentsMargins(0, 0, 0, 0)
        bar_layout.setSpacing(0)
        self._page_buttons: dict[str, QPushButton] = {}
        self._page_group = QButtonGroup(self)
        self._page_group.setExclusive(True)
        for page_id, glyph, tooltip in _PAGES:
            button = QPushButton(glyph)
            button.setObjectName("activityButton")
            button.setCheckable(True)
            button.setToolTip(tooltip)
            button.clicked.connect(lambda _checked=False, pid=page_id: self._show_page(pid))
            self._page_group.addButton(button)
            self._page_buttons[page_id] = button
            bar_layout.addWidget(button)
        bar_layout.addStretch(1)
        root.addWidget(bar)

        # Page stack.
        self.stack = QStackedWidget(central)
        self._pages: dict[str, QWidget] = {
            "connection": self.connection_page,
            "browser": self.browser_page,
        }
        for page in self._pages.values():
            self.stack.addWidget(page)
        root.addWidget(self.stack, 1)

        self.setCentralWidget(central)

        # Docks.
        self.addDockWidget(Qt.RightDockWidgetArea, self.inspector_dock)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.log_dock)
        self.inspector_dock.setMinimumWidth(320)

        # Status bar.
        self.status_message = QLabel("Ready.")
        self.statusBar().addWidget(self.status_message, 1)
        self.session_label = QLabel("no session")
        self.statusBar().addPermanentWidget(self.session_label)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        exit_action = QAction("E&xit", self)
        exit_action.setShortcut(QKeySequence("Ctrl+Q"))
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        view_menu = self.menuBar().addMenu("&View")
        for page_id, _glyph, name in _PAGES:
            action = QAction(name, self)
            action.triggered.connect(lambda _checked=False, pid=page_id: self._show_page(pid))
            view_menu.addAction(action)
        view_menu.addSeparator()
        inspector_action = self.inspector_dock.toggleViewAction()
        inspector_action.setText("Inspector")
        view_menu.addAction(inspector_action)
        log_action = self.log_dock.toggleViewAction()
        log_action.setText("Log")
        view_menu.addAction(log_action)
        view_menu.addSeparator()
        theme_menu = view_menu.addMenu("Appearance")
        for mode in THEME_MODES:
            action = QAction(mode.capitalize(), self)
            action.setCheckable(True)
            action.setChecked(self._settings.theme == mode)
            action.triggered.connect(lambda _checked=False, m=mode: self._apply_theme_mode(m))
            theme_menu.addAction(action)
        self._theme_actions = theme_menu

        help_menu = self.menuBar().addMenu("&Help")
        about_action = QAction("&About", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

    def _wire(self) -> None:
        self.connection_page.connected.connect(self._on_connected)
        self.connection_page.disconnected.connect(self._on_disconnected)
        self.browser_page.selection_changed.connect(self.inspector_dock.panel.set_target)

    # -- page switching ----------------------------------------------------
    def _show_page(self, page_id: str) -> None:
        page = self._pages.get(page_id)
        if page is None:  # pragma: no cover - defensive
            return
        self.stack.setCurrentWidget(page)
        button = self._page_buttons.get(page_id)
        if button is not None:
            button.setChecked(True)

    def current_page_id(self) -> str:
        for page_id, page in self._pages.items():
            if page is self.stack.currentWidget():
                return page_id
        return ""

    # -- session state -----------------------------------------------------
    def _on_connected(self, info: ConnectionInfo) -> None:
        self.browser_page.set_connected(True, info)
        self.inspector_dock.panel.set_connected(True, info)
        self.session_label.setText(info.endpoint_url)
        self.status_message.setText(f"Connected to {info.endpoint_url}.")
        # After connecting, the operator usually wants to browse.
        self._show_page("browser")

    def _on_disconnected(self) -> None:
        self.browser_page.set_connected(False)
        self.inspector_dock.panel.set_connected(False)
        self.session_label.setText("no session")
        self.status_message.setText("Disconnected.")

    # -- appearance --------------------------------------------------------
    def _apply_theme_mode(self, mode: str) -> None:
        from PySide6.QtWidgets import QApplication

        self._settings.theme = mode
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, mode)
        for action in self._theme_actions.actions():
            action.setChecked(action.text().lower() == mode)
        self._settings.save()

    def _show_about(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.about(
            self,
            "About OPC UA Workbench",
            f"OPC UA Workbench {__version__}\n\n"
            "A dockable multi-session OPC UA engineering workbench.\n"
            "Read-only vertical slice: connect, browse, inspect.",
        )

    # -- lifecycle ---------------------------------------------------------
    def shutdown(self) -> None:
        """Cancel page work and release the docks. Called before the loop stops."""
        for page in self._pages.values():
            page.shutdown()
        self.inspector_dock.shutdown()
        self.log_dock.shutdown()
