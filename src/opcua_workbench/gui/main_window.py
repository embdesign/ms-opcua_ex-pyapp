"""The workbench window shell.

Layout model (the docking workbench):

* a VS Code-like **activity bar** on the left switches the central page;
* the central area holds the session pages, ordered by the on-site workflow
  (connect, check the server, browse, observe live data, events, history,
  verify with checks, compare, export);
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
from .tabs.browser_tab import BrowserTab
from .tabs.compare_tab import CompareTab
from .tabs.connection_tab import ConnectionPage
from .tabs.events_tab import EventsTab
from .tabs.export_tab import ExportTab
from .tabs.history_tab import HistoryTab
from .tabs.inspector_tab import InspectorDock
from .tabs.log_tab import LogDock
from .tabs.monitor_tab import MonitorTab
from .tabs.server_tab import ServerTab
from .tabs.tests_tab import TestsTab
from .theme import THEME_MODES, apply_theme

_logger = logging.getLogger(__name__)

#: (page id, button glyph, tooltip) in activity-bar order. Glyphs are text so
#: the app needs no icon assets; the tooltip carries the name. The order follows
#: an on-site walk of the device: connect, check the server, browse, observe,
#: events, history, verify, compare, report.
_PAGES = (
    ("connection", "⚭", "Connection"),
    ("server", "📊", "Server"),
    ("browser", "🗂", "Address space"),
    ("monitor", "📈", "Live monitor"),
    ("events", "🔔", "Events"),
    ("history", "🕒", "History"),
    ("tests", "✔", "Tests"),
    ("compare", "⇄", "Compare"),
    ("export", "⤓", "Export"),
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
        self.server_page = ServerTab(runner, service, self)
        self.browser_page = BrowserTab(runner, service, self)
        self.monitor_page = MonitorTab(runner, service, self)
        # "Use browser selection" must read this session's tree, never a global.
        self.events_page = EventsTab(
            runner, service, selection_provider=self.browser_page.current_node_id, parent=self
        )
        self.history_page = HistoryTab(
            runner, service, selection_provider=self.browser_page.current_node_id, parent=self
        )
        self.tests_page = TestsTab(
            runner, service, settings, self, selection_provider=self.browser_page.current_node_id
        )
        self.compare_page = CompareTab(runner, settings, self)
        self.export_page = ExportTab(
            runner, service, settings, self, selection_provider=self.browser_page.current_node_id
        )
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
            "server": self.server_page,
            "browser": self.browser_page,
            "monitor": self.monitor_page,
            "events": self.events_page,
            "history": self.history_page,
            "tests": self.tests_page,
            "compare": self.compare_page,
            "export": self.export_page,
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
        # The address-space tree marks the nodes this session's monitor holds, and
        # the browser's toolbar hands work to the monitor and export pages.
        self.monitor_page.items_changed.connect(self._on_monitored_items_changed)
        self.browser_page.monitor_requested.connect(self._on_monitor_requested)
        self.browser_page.download_requested.connect(self._on_download_requested)
        self.export_page.snapshot_ready.connect(self.browser_page.set_snapshot)
        self.export_page.busy_changed.connect(self._on_export_busy)
        # Reports from the pages land in the log; the Compare page reports through
        # the status bar and the log. It owns no client and downloads through the
        # connected session's service.
        self.export_page.export_finished.connect(self._report)
        self.tests_page.report_ready.connect(self._report)
        self.events_page.report_ready.connect(self._report)
        self.compare_page.message.connect(self._on_compare_message)
        self.compare_page.report.connect(self._on_compare_report)

    # -- cross-page hand-offs ---------------------------------------------
    def _on_monitored_items_changed(self) -> None:
        """Keep the address-space markers in sync with this session's monitor list."""
        self.browser_page.set_monitored_nodes(
            self.monitor_page.monitored_node_ids(),
            active=self.monitor_page.is_running,
        )

    def _on_monitor_requested(self, node_id: str) -> None:
        # Deliberately keep the current page so the operator can queue up more
        # nodes without losing their place in the address space.
        if self.monitor_page.add_node(node_id):
            self.status_message.setText(f"{node_id} added to the live monitor.")

    def _on_download_requested(self, node_id: str) -> None:
        self.export_page.set_selected_node(node_id)
        self._show_page("export")
        self.status_message.setText(f"Subtree {node_id} selected for download.")

    def _on_export_busy(self, busy: bool) -> None:
        self.status_message.setText("Downloading address space…" if busy else "")

    def _report(self, text: str) -> None:
        _logger.info("%s", text)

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

    def show_tab(self, widget: QWidget) -> None:
        """Make the page hosting ``widget`` visible (used by tests and any
        cross-page jump)."""
        if widget is None:
            return
        for page_id, page in self._pages.items():
            if page is widget or page.isAncestorOf(widget):
                self._show_page(page_id)
                return

    # -- session state -----------------------------------------------------
    @property
    def service(self):
        """The session's service, exposed so the Compare page can treat this
        window as a one-session workspace (it reads ``workspace.service``)."""
        return self._service

    def _session_pages(self) -> tuple:
        """The pages that follow the connection state (all but Compare, which
        reads the session list instead)."""
        return (
            self.server_page,
            self.browser_page,
            self.monitor_page,
            self.events_page,
            self.history_page,
            self.tests_page,
            self.export_page,
        )

    def _on_connected(self, info: ConnectionInfo) -> None:
        for page in self._session_pages():
            page.set_connected(True, info)
        self.export_page.refresh_namespaces()
        # Single-session window: offer this session as both Compare sides plus the
        # saved-file sources the page adds itself.
        self.compare_page.set_sessions([(self, info.endpoint_url or "current session")])
        self.inspector_dock.panel.set_connected(True, info)
        self.session_label.setText(info.endpoint_url)
        self.status_message.setText(f"Connected to {info.endpoint_url}.")
        # After connecting, the operator usually wants to browse.
        self._show_page("browser")

    def _on_disconnected(self) -> None:
        for page in self._session_pages():
            page.set_connected(False)
        self.compare_page.set_sessions([])
        self.inspector_dock.panel.set_connected(False)
        self.session_label.setText("no session")
        self.status_message.setText("Disconnected.")

    def _on_compare_message(self, text: str, _timeout_ms: int = 0) -> None:
        self.status_message.setText(text)

    def _on_compare_report(self, text: str) -> None:
        _logger.info("compare: %s", text)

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
            "Read-only engineering workflows: connect, browse, inspect, monitor, "
            "events, history, functional checks, comparison and export. "
            "Nothing is written and no method is called.",
        )

    # -- lifecycle ---------------------------------------------------------
    def shutdown(self) -> None:
        """Cancel page work and release the docks. Called before the loop stops."""
        for page in self._pages.values():
            page.shutdown()
        self.inspector_dock.shutdown()
        self.log_dock.shutdown()
