"""The workbench window shell.

It owns navigation, the editor grid, the docks, the status bar and shutdown.
Session state lives in ``SessionManager``; page behaviour lives in ``pages/``.
"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QToolBar,
)

from .. import __version__
from ..config import AppSettings
from ..defaults import DEFAULT_LAYOUT_NAME
from ..errors import ConfigurationError
from ..layouts import LayoutStore
from ..logging_setup import LogBus
from ..models import ConnectionInfo, LayoutDocument, NodeDetails
from ..opcua import WorkbenchService
from ..operator_text import GUARDED_SURFACE_NOTE
from ..project import DEFAULT_PAGE, DEFAULT_START_NODE_ID, ProjectDocument, ProjectSession
from ..shortcuts import standard_registry
from .activity import ACTIVITIES, DEFAULT_ACTIVITY, ActivitySpec, activity_spec
from .async_runner import AsyncRunner
from .command_palette import CommandPalette
from .dock_registry import DOCK_IDS, INSPECTOR_DOCK_ID, LOG_DOCK_ID
from .editor_grid import EditorGrid
from .focus import focus_next
from .inspector import InspectorPanel
from .log_dock import LogDock
from .pages.address_space_page import AddressSpacePage
from .pages.checks_page import ChecksPage
from .pages.compare_page import ComparePage
from .pages.condition_page import ConditionPage
from .pages.events_page import EventsPage
from .pages.export_page import ExportPage
from .pages.history_page import HistoryPage
from .pages.monitor_page import MonitorPage
from .pages.node_page import NodePage
from .pages.recording_page import RecordingPage
from .pages.recordings_page import RecordingsPage
from .pages.sequence_page import SequencePage
from .pages.server_status_page import ServerStatusPage
from .pages.sessions_page import SessionsPage
from .pages.settings_page import SettingsPage
from .pages.write_page import WritePage
from .session_context import SessionContext
from .session_manager import SessionManager

_logger = logging.getLogger(__name__)

EDITOR_KEY_PREFIX = "activity:"

#: Activities whose pages belong to one session and are never shared between panes.
SESSION_BOUND_PAGES = frozenset({"sessions", "address_space", "write", "nodes", "sequences"})


class WorkbenchWindow(QMainWindow):
    """Activity bar, editor grid, Inspector and Log docks."""

    def __init__(
        self,
        *,
        runner: AsyncRunner,
        manager: SessionManager,
        settings: AppSettings,
        layouts: LayoutStore,
        log_bus: LogBus,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._manager = manager
        self._settings = settings
        self._layouts = layouts
        self._log_bus = log_bus
        self._pages: dict[str, object] = {}
        self._session_pages: dict[str, dict[str, object]] = {}
        self._session_editors: dict[str, SessionsPage] = {}
        self._activity_actions: dict[str, QAction] = {}
        self._command_actions: dict[str, QAction] = {}
        self._palette: CommandPalette | None = None
        self._project_path: Path | None = None
        self.commands = standard_registry()
        self._export_page: ExportPage | None = None
        self._server_page: ServerStatusPage | None = None
        self._monitor_page: MonitorPage | None = None
        self._events_page: EventsPage | None = None
        self._condition_page: ConditionPage | None = None
        self._history_page: HistoryPage | None = None
        self._checks_page: ChecksPage | None = None
        self._shut_down = False

        self.setWindowTitle(f"OPC UA Workbench {__version__}")
        self.setMinimumSize(900, 600)
        self.resize(1280, 820)

        self.editor_grid = EditorGrid(self)
        self.setCentralWidget(self.editor_grid)

        self.status_label = QLabel("Ready.", self)
        self.statusBar().addWidget(self.status_label, 1)
        self.session_label = QLabel("No session", self)
        self.statusBar().addPermanentWidget(self.session_label)

        self._build_activity_bar()
        self._build_docks()
        self._build_commands()
        self._build_menus()

        self.inspector.show_placeholder("Connect a session and select a node in the address space.")
        self._manager.active_changed.connect(self._on_active_session)
        self._on_active_session(self._manager.active)
        self._apply_default_layout()
        fallback = self._settings.active_activity or DEFAULT_ACTIVITY
        self._open_activity(fallback, persist=False)

    # -- construction -----------------------------------------------------
    def _build_activity_bar(self) -> None:
        bar = QToolBar("Activities", self)
        bar.setObjectName("activityBar")
        bar.setOrientation(Qt.Orientation.Vertical)
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, bar)
        bar.setAccessibleName("Activities")
        self.activity_bar = bar

        group = QActionGroup(self)
        group.setExclusive(True)
        for spec in ACTIVITIES:
            action = QAction(spec.short, self)
            action.setObjectName(f"activity_{spec.id}")
            action.setToolTip(spec.title)
            action.setData(spec.id)
            action.setCheckable(True)
            action.triggered.connect(functools.partial(self._on_activity_action, spec.id))
            group.addAction(action)
            bar.addAction(action)
            button = bar.widgetForAction(action)
            if button is not None:
                button.setAccessibleName(spec.title)
            self._activity_actions[spec.id] = action

    def _build_docks(self) -> None:
        self.inspector = InspectorPanel(self)
        inspector_dock = QDockWidget("Inspector", self)
        inspector_dock.setObjectName("inspectorDock")
        inspector_dock.setAccessibleName("Inspector dock")
        inspector_dock.setWidget(self.inspector)
        inspector_dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, inspector_dock)

        self.log_panel = LogDock(self._log_bus, self._runner, self)
        log_dock = QDockWidget("Log", self)
        log_dock.setObjectName("logDock")
        log_dock.setAccessibleName("Log dock")
        log_dock.setWidget(self.log_panel)
        log_dock.setAllowedAreas(
            Qt.DockWidgetArea.BottomDockWidgetArea | Qt.DockWidgetArea.TopDockWidgetArea
        )
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, log_dock)

        self._docks: dict[str, QDockWidget] = {
            INSPECTOR_DOCK_ID: inspector_dock,
            LOG_DOCK_ID: log_dock,
        }

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self._command_actions["file.new_session"])
        file_menu.addSeparator()
        for command_id in (
            "file.open_project",
            "file.save_project",
            "file.save_project_as",
        ):
            file_menu.addAction(self._command_actions[command_id])
        file_menu.addSeparator()
        file_menu.addAction(self._command_actions["file.quit"])

        view_menu = self.menuBar().addMenu("&View")
        for command_id in ("view.save_layout", "view.reset_layout"):
            view_menu.addAction(self._command_actions[command_id])
        view_menu.addSeparator()
        view_menu.addAction(self._docks[INSPECTOR_DOCK_ID].toggleViewAction())
        view_menu.addAction(self._docks[LOG_DOCK_ID].toggleViewAction())
        view_menu.addSeparator()
        for command_id in ("view.focus_cycle", "view.focus_cycle_back"):
            view_menu.addAction(self._command_actions[command_id])
        view_menu.addSeparator()
        for command_id in ("view.next_session", "view.previous_session"):
            view_menu.addAction(self._command_actions[command_id])

        go_menu = self.menuBar().addMenu("&Go")
        for spec in ACTIVITIES:
            command_id = f"view.goto.{spec.id}"
            action = self._command_actions.get(command_id)
            if action is not None:
                go_menu.addAction(action)

        help_menu = self.menuBar().addMenu("&Help")
        for command_id in ("help.command_palette", "help.about"):
            help_menu.addAction(self._command_actions[command_id])

    # -- commands ---------------------------------------------------------
    def _build_commands(self) -> None:
        """One QAction per registry command; the palette routes to the same ids."""
        keys = self.commands.key_map()
        for spec in self.commands.commands():
            action = QAction(spec.title, self)
            action.setObjectName(f"command_{spec.id}")
            action.setData(spec.id)
            if spec.id in keys:
                action.setShortcut(QKeySequence(keys[spec.id]))
                action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            action.triggered.connect(functools.partial(self.run_command, spec.id))
            self.addAction(action)
            self._command_actions[spec.id] = action

    def run_command(self, command_id: str) -> bool:
        """The single dispatcher for menu actions and the command palette."""
        try:
            self.commands.command(command_id)
        except ConfigurationError:
            self._set_status(f"{command_id!r} is not a command of this build.")
            return False
        if command_id == "file.quit":
            self.close()
            return True
        if command_id == "file.new_session":
            self.new_session()
            return True
        if command_id == "view.next_session":
            self.cycle_session(1)
            return True
        if command_id == "view.previous_session":
            self.cycle_session(-1)
            return True
        if command_id == "file.open_project":
            self.choose_open_project()
            return True
        if command_id == "file.save_project":
            self.choose_save_project()
            return True
        if command_id == "file.save_project_as":
            self.choose_save_project(always_ask=True)
            return True
        if command_id == "view.save_layout":
            self.save_layout()
            return True
        if command_id == "view.reset_layout":
            self.reset_layout()
            return True
        if command_id == "view.toggle_inspector":
            dock = self._docks[INSPECTOR_DOCK_ID]
            dock.setVisible(not dock.isVisible())
            return True
        if command_id == "view.toggle_log":
            dock = self._docks[LOG_DOCK_ID]
            dock.setVisible(not dock.isVisible())
            return True
        if command_id == "view.focus_cycle":
            focus_next(self)
            return True
        if command_id == "view.focus_cycle_back":
            focus_next(self, reverse=True)
            return True
        if command_id == "help.command_palette":
            self.open_command_palette()
            return True
        if command_id == "help.about":
            self._on_about()
            return True
        if command_id.startswith("view.goto."):
            activity = command_id.removeprefix("view.goto.")
            self._open_activity(activity)
            return True
        self._set_status(f"{command_id} has no handler in this build.")
        return False

    def open_command_palette(self) -> CommandPalette:
        if self._palette is None:
            self._palette = CommandPalette(self.commands, self)
            self._palette.command_chosen.connect(self.run_command)
        self._palette.filter_edit.clear()
        self._palette.show()
        self._palette.raise_()
        self._palette.activateWindow()
        self._palette.filter_edit.setFocus()
        return self._palette

    # -- navigation -------------------------------------------------------
    def activity_action(self, activity_id: str) -> QAction | None:
        return self._activity_actions.get(activity_id)

    def _on_activity_action(self, activity_id: str, _checked: bool = False) -> None:
        self._open_activity(activity_id)

    def _open_activity(self, activity_id: str, *, persist: bool = True) -> object:
        spec = activity_spec(activity_id)
        page = self._page_for(spec)
        key = self._editor_key(spec)
        self.editor_grid.open_editor(key, spec.title, page)
        action = self._activity_actions.get(spec.id)
        if action is not None:
            action.setChecked(True)
        if persist:
            self._settings.active_activity = spec.id
        return page

    def _editor_key(self, spec: ActivitySpec) -> str:
        """A session-bound page gets its own tab per session; window pages do not."""
        if spec.id not in SESSION_BOUND_PAGES:
            return f"{EDITOR_KEY_PREFIX}{spec.id}"
        return f"session:{self._session_id()}:{spec.id}"

    def session_editor(self, session_id: str) -> SessionsPage | None:
        return self._session_editors.get(session_id)

    def _page_for(self, spec: ActivitySpec):
        if spec.id == "sessions":
            return self._sessions_editor()
        if spec.id in SESSION_BOUND_PAGES:
            return self._session_activity_page(spec)

        existing = self._pages.get(spec.id)
        if existing is not None:
            return existing

        page: object
        if spec.id == "address_space":
            address_space = AddressSpacePage(self._runner, self._manager, self)
            address_space.status_changed.connect(self._set_status)
            address_space.details_requested.connect(self._on_details_requested)
            address_space.export_requested.connect(self._on_export_requested)
            address_space.monitor_requested.connect(self._on_monitor_requested)
            address_space.condition_requested.connect(self._on_condition_requested)
            address_space.history_requested.connect(self._on_history_requested)
            page = address_space
        elif spec.id == "compare":
            compare = ComparePage(self._runner, self)
            compare.status_changed.connect(self._set_status)
            page = compare
        elif spec.id == "recordings":
            recordings = RecordingsPage(
                self._settings, self, protected_provider=self._active_recording_paths
            )
            recordings.status_changed.connect(self._set_status)
            page = recordings
        elif spec.id == "settings":
            page = SettingsPage(self._settings, self._manager, self._layouts, self)
            page.status_changed.connect(self._set_status)
            page.setting_applied.connect(self._on_setting_applied)
        else:  # pragma: no cover - ACTIVITIES lists every page that exists
            raise KeyError(f"No page for activity {spec.id!r}")
        self._pages[spec.id] = page
        return page

    def _session_activity_page(self, spec: ActivitySpec):
        """One address-space/export page per session, bound to that session."""
        session_id = self._session_id()
        pages = self._session_pages.setdefault(session_id, {})
        existing = pages.get(spec.id)
        if existing is not None:
            self._pages[spec.id] = existing
            return existing
        context = self._manager.active
        page: object
        if spec.id == "address_space":
            address_space = AddressSpacePage(self._runner, self._manager, self, context=context)
            address_space.status_changed.connect(self._set_status)
            address_space.details_requested.connect(self._on_details_requested)
            address_space.export_requested.connect(self._on_export_requested)
            address_space.monitor_requested.connect(self._on_monitor_requested)
            address_space.condition_requested.connect(self._on_condition_requested)
            address_space.history_requested.connect(self._on_history_requested)
            page = address_space
        elif spec.id == "write":
            session_id = self._session_id()
            write = WritePage(
                self._runner,
                self._manager,
                self._settings,
                self,
                context=context,
                tap_provider=lambda: self._tap_for(session_id),
            )
            write.status_changed.connect(self._set_status)
            page = write
        elif spec.id == "nodes":
            session_id = self._session_id()
            nodes = NodePage(
                self._runner,
                self._manager,
                self._settings,
                self,
                context=context,
                tap_provider=lambda: self._tap_for(session_id),
            )
            nodes.status_changed.connect(self._set_status)
            page = nodes
        elif spec.id == "sequences":
            session_id = self._session_id()
            sequence = SequencePage(
                self._runner,
                self._manager,
                self._settings,
                self,
                context=context,
                tap_provider=lambda: self._tap_for(session_id),
            )
            sequence.status_changed.connect(self._set_status)
            page = sequence
        else:  # pragma: no cover - SESSION_BOUND_PAGES lists what exists
            raise KeyError(f"No session page for activity {spec.id!r}")
        pages[spec.id] = page
        self._pages[spec.id] = page
        return page

    def _sessions_editor(self) -> SessionsPage:
        """One Sessions editor per session, bound to that session's context."""
        context = self._manager.active
        session_id = context.session_id if context is not None else "none"
        editor = self._session_editors.get(session_id)
        if editor is not None:
            self._pages["sessions"] = editor
            return editor
        editor = SessionsPage(
            self._runner,
            self._manager,
            self._settings,
            self,
            context=context,
            tap_provider=lambda: self._tap_for(session_id),
        )
        editor.status_changed.connect(self._set_status)
        editor.session_ready.connect(self._on_session_ready)
        editor.server_status_requested.connect(self._on_server_status_requested)
        editor.events_requested.connect(self._on_events_requested)
        editor.recording_requested.connect(self._on_recording_requested)
        editor.checks_requested.connect(self._on_checks_requested)
        self._session_editors[session_id] = editor
        self._pages["sessions"] = editor
        return editor

    def page(self, activity_id: str):
        return self._pages.get(activity_id)

    # -- session ----------------------------------------------------------
    def _on_session_ready(self, context: SessionContext) -> None:
        self._on_active_session(context)
        self._open_activity("address_space")

    def _on_active_session(self, context: SessionContext | None) -> None:
        if context is not None:
            context.connection_changed.connect(self._on_connection_changed)
        self._refresh_session_label()
        # The window-level page keys always name the active session's instances.
        for key in SESSION_BOUND_PAGES:
            page = self._session_pages.get(self._session_id(), {}).get(key)
            if page is not None:
                self._pages[key] = page
        settings_page = self._pages.get("settings")
        if isinstance(settings_page, SettingsPage):
            settings_page.refresh()

    def _on_connection_changed(self, connection: ConnectionInfo | None) -> None:
        self._refresh_session_label()
        if connection is None:
            self.inspector.show_placeholder("Select a node in the address space.")

    def _refresh_session_label(self) -> None:
        context = self._manager.active
        self.session_label.setText(context.label() if context is not None else "No session")

    # -- per-session tool editors -----------------------------------------
    def _session_id(self) -> str:
        context = self._manager.active
        return context.session_id if context is not None else "none"

    def _tool_page(self, kind: str, factory):
        """One tool editor per session, kept apart from the other panes' pages."""
        session_id = self._session_id()
        pages = self._session_pages.setdefault(session_id, {})
        existing = pages.get(kind)
        if existing is not None:
            return existing
        page = factory()
        pages[kind] = page
        return page

    def _active_tool_page(self, kind: str):
        return self._session_pages.get(self._session_id(), {}).get(kind)

    def _tool_key(self, kind: str) -> str:
        return f"session:{self._session_id()}:tool:{kind}"

    @property
    def server_status_page(self) -> ServerStatusPage | None:
        page = self._active_tool_page("server")
        return page if isinstance(page, ServerStatusPage) else None

    def _on_server_status_requested(self) -> None:
        page = self._tool_page(
            "server",
            lambda: self._new_tool(ServerStatusPage(self._runner, self._manager, self)),
        )
        self.editor_grid.open_editor(self._tool_key("server"), "Server status", page)
        page.refresh()

    @property
    def export_page(self) -> ExportPage | None:
        page = self._active_tool_page("export")
        return page if isinstance(page, ExportPage) else None

    @property
    def monitor_page(self) -> MonitorPage | None:
        page = self._active_tool_page("monitor")
        return page if isinstance(page, MonitorPage) else None

    def _new_tool(self, page):
        page.status_changed.connect(self._set_status)
        return page

    def _on_monitor_requested(self, node_id: str) -> None:
        session_id = self._session_id()
        page = self._tool_page(
            "monitor",
            lambda: self._new_tool(MonitorPage(self._runner, self._manager, self)),
        )
        page.set_tap_provider(lambda: self._tap_for(session_id))
        self.editor_grid.open_editor(self._tool_key("monitor"), "Live monitor", page)
        page.add_node(node_id)
        self._set_status(f"Live monitor opened for {node_id}. Press Start to subscribe.")

    @property
    def events_page(self) -> EventsPage | None:
        page = self._active_tool_page("events")
        return page if isinstance(page, EventsPage) else None

    @property
    def condition_page(self) -> ConditionPage | None:
        page = self._active_tool_page("condition")
        return page if isinstance(page, ConditionPage) else None

    @property
    def history_page(self) -> HistoryPage | None:
        page = self._active_tool_page("history")
        return page if isinstance(page, HistoryPage) else None

    @property
    def checks_page(self) -> ChecksPage | None:
        page = self._active_tool_page("checks")
        return page if isinstance(page, ChecksPage) else None

    @property
    def recording_page(self) -> RecordingPage | None:
        page = self._active_tool_page("recording")
        return page if isinstance(page, RecordingPage) else None

    def _tap_for(self, session_id: str):
        """The tap of that session's recording, or ``None`` while nothing records."""
        page = self._session_pages.get(session_id, {}).get("recording")
        return page.tap() if isinstance(page, RecordingPage) else None

    def _on_setting_applied(self, key: str) -> None:
        """Let the guarded page follow the master enable without a restart."""
        if key != "guarded_operations_enabled":
            return
        for pages in self._session_pages.values():
            for key_name in ("write", "nodes", "sequences"):
                page = pages.get(key_name)
                if isinstance(page, (WritePage, NodePage, SequencePage)):
                    page.refresh_master_enable()

    def _active_recording_paths(self) -> set[Path]:
        """Recordings a session is still writing: retention must never touch them."""
        active: set[Path] = set()
        for pages in self._session_pages.values():
            page = pages.get("recording")
            if isinstance(page, RecordingPage) and page.is_recording():
                recording = page.recording
                if recording is not None:
                    active.add(Path(recording.path))
        return active

    def _on_recording_requested(self) -> None:
        page = self._tool_page(
            "recording",
            lambda: self._new_tool(
                RecordingPage(self._runner, self._manager, self._settings, self)
            ),
        )
        self.editor_grid.open_editor(self._tool_key("recording"), "Recording", page)
        self._set_status(
            "Recording editor opened. Name a file and press Start; values and events of this "
            "session are then stored as they arrive."
        )

    def _on_checks_requested(self) -> None:
        page = self._tool_page(
            "checks",
            lambda: self._new_tool(ChecksPage(self._runner, self._manager, self)),
        )
        self.editor_grid.open_editor(self._tool_key("checks"), "Checks", page)
        page.run()

    def _on_history_requested(self, node_id: str) -> None:
        page = self._tool_page(
            "history",
            lambda: self._new_tool(HistoryPage(self._runner, self._manager, self)),
        )
        self.editor_grid.open_editor(self._tool_key("history"), "History", page)
        page.set_node(node_id)
        page.read()

    def _on_condition_requested(self, node_id: str) -> None:
        page = self._tool_page(
            "condition",
            lambda: self._new_tool(ConditionPage(self._runner, self._manager, self)),
        )
        self.editor_grid.open_editor(self._tool_key("condition"), "Condition state", page)
        page.set_node(node_id)
        page.read()

    def _on_events_requested(self) -> None:
        session_id = self._session_id()
        page = self._tool_page(
            "events",
            lambda: self._new_tool(EventsPage(self._runner, self._manager, self)),
        )
        page.set_tap_provider(lambda: self._tap_for(session_id))
        self.editor_grid.open_editor(self._tool_key("events"), "Live events", page)
        self._set_status("Live events opened. Choose a notifier node and press Start.")

    def _on_export_requested(self, node_id: str) -> None:
        page = self._tool_page(
            "export",
            lambda: self._new_tool(ExportPage(self._runner, self._manager, self)),
        )
        self.editor_grid.open_editor(self._tool_key("export"), "Download & export", page)
        page.set_start_node(node_id)
        self._set_status(f"Download & export opened for {node_id}.")

    def _on_details_requested(self, node_id: str) -> None:
        context = self._manager.active
        if context is None or not context.is_connected:
            self.inspector.show_error(node_id, "Connect a session before inspecting a node.")
            return
        service: WorkbenchService = context.service
        self.inspector.show_loading(node_id)
        self._runner.submit(
            lambda: service.read_node_details(node_id),
            key=f"details:{node_id}",
            on_done=functools.partial(self._on_details, node_id),
            on_error=functools.partial(self._on_details_error, node_id),
        )

    def _on_details(self, node_id: str, details: NodeDetails) -> None:
        if details.node_id != node_id:
            self._set_status(f"A stale detail result for {node_id} was dropped.")
            return
        self.inspector.show_details(details)
        self._set_status(f"{details.node_id} inspected: {len(details.attribute_rows())} attribute row(s).")

    def _on_details_error(self, node_id: str, message: str) -> None:
        self.inspector.show_error(node_id, message)
        self._set_status(f"Reading {node_id} failed: {message}")

    # -- sessions ---------------------------------------------------------
    def new_session(self) -> SessionContext:
        """Create and activate a session; a new session is never connected."""
        context = self._manager.create_session()
        self._manager.activate(context)
        self._set_status(
            f"Session {context.session_id} created and active. Nothing was connected."
        )
        return context

    def cycle_session(self, step: int) -> SessionContext | None:
        sessions = self._manager.sessions
        if len(sessions) < 2:
            self._set_status("Only one session is open; create another with New session.")
            return self._manager.active
        active = self._manager.active
        index = sessions.index(active) if active in sessions else 0
        target = sessions[(index + step) % len(sessions)]
        self._manager.activate(target)
        self._set_status(f"Active session {target.session_id}. Nothing was connected by the switch.")
        return target

    # -- project ----------------------------------------------------------
    @property
    def project_path(self) -> Path | None:
        return self._project_path

    def project_state(self) -> ProjectDocument:
        """The portable intent of this window: endpoint, start node, open page."""
        sessions_page = self._pages.get("sessions")
        address_page = self._pages.get("address_space")
        endpoint = (
            sessions_page.current_endpoint()
            if isinstance(sessions_page, SessionsPage)
            else self._settings.last_endpoint
        )
        start_node = (
            address_page.current_start_node()
            if isinstance(address_page, AddressSpacePage)
            else DEFAULT_START_NODE_ID
        )
        activity = self._settings.active_activity or DEFAULT_PAGE
        return ProjectDocument(
            sessions=[
                ProjectSession(
                    name="session",
                    endpoint_url=endpoint,
                    start_node_id=start_node,
                    active_page=activity,
                )
            ],
            active_session=0,
        )

    def apply_project(self, document: ProjectDocument) -> bool:
        """Fill the fields a project records; never discover, connect, subscribe or send."""
        if not document.sessions:
            self._set_status("The project contains no session; nothing was applied.")
            return False
        index = document.active_session if 0 <= document.active_session < len(document.sessions) else 0
        entry = document.sessions[index]
        sessions_page = self._pages.get("sessions")
        if isinstance(sessions_page, SessionsPage):
            sessions_page.set_endpoint(entry.endpoint_url)
        address_page = self._pages.get("address_space")
        if isinstance(address_page, AddressSpacePage):
            address_page.set_start_node(entry.start_node_id)
        activity = entry.active_page or DEFAULT_PAGE
        if activity in {spec.id for spec in ACTIVITIES}:
            self._open_activity(activity, persist=False)
        problems = document.problems()
        suffix = f" Problems: {' '.join(problems)}" if problems else ""
        self._set_status(
            f"Project filled in: {entry.endpoint_url}, start node {entry.start_node_id}. "
            f"Nothing was connected.{suffix}"
        )
        return True

    def save_project(self, path: Path | str) -> None:
        target = Path(path)
        document = self.project_state()
        self._set_status(f"Writing {target}…")
        self._runner.submit_call(
            document.save,
            target,
            on_done=functools.partial(self._on_project_saved, target),
            on_error=functools.partial(self._on_project_error, "save"),
        )

    def open_project(self, path: Path | str) -> None:
        target = Path(path)
        self._set_status(f"Reading {target}…")
        self._runner.submit_call(
            ProjectDocument.load,
            target,
            on_done=functools.partial(self._on_project_loaded, target),
            on_error=functools.partial(self._on_project_error, "open"),
        )

    def choose_save_project(self, always_ask: bool = False) -> None:
        target = None if always_ask else self._project_path
        if target is None:
            chosen, _filter = QFileDialog.getSaveFileName(
                self, "Save project", str(self._project_path or "project.wb-project.json"),
                "OPC UA Workbench project (*.json)",
            )
            if not chosen:
                return
            target = Path(chosen)
        self.save_project(target)

    def choose_open_project(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(
            self, "Open project", "", "OPC UA Workbench project (*.json)"
        )
        if chosen:
            self.open_project(Path(chosen))

    def _on_project_saved(self, target: Path, _result: object = None) -> None:
        self._project_path = target
        self._settings.last_project_path = str(target)
        self._set_status(f"Project saved to {target} (no credentials, no geometry).")

    def _on_project_loaded(self, target: Path, document: ProjectDocument) -> None:
        self._project_path = target
        self._settings.last_project_path = str(target)
        self.apply_project(document)

    def _on_project_error(self, action: str, message: str) -> None:
        self._set_status(f"Project {action} failed: {message}")

    # -- layout -----------------------------------------------------------
    def capture_layout(self, name: str = DEFAULT_LAYOUT_NAME) -> LayoutDocument:
        state = bytes(self.saveState().toBase64()).decode("ascii")
        return LayoutDocument(
            name=name,
            dock_state={"window_state": state},
            editor_state={"active_activity": self._settings.active_activity},
            active_activity=self._settings.active_activity,
        )

    def apply_layout(self, document: LayoutDocument) -> list[str]:
        state = document.dock_state.get("window_state")
        ignored = [key for key in document.dock_state if key != "window_state"]
        if isinstance(state, str) and state:
            restored = self.restoreState(QByteArray.fromBase64(state.encode("ascii")))
            if not restored:
                self._set_status("The saved dock layout could not be restored; the default layout is used.")
        activity = str(
            document.editor_state.get("active_activity") or document.active_activity or DEFAULT_ACTIVITY
        )
        if activity in {spec.id for spec in ACTIVITIES}:
            self._open_activity(activity, persist=False)
        return sorted(ignored)

    def save_layout(self) -> None:
        dropped = self._layouts.save(self.capture_layout(), valid_dock_ids=DOCK_IDS)
        if dropped:
            self._set_status(f"Layout saved. Unknown dock id(s) were dropped: {', '.join(dropped)}.")
        else:
            self._set_status("Layout saved (machine-local; never written into a project).")

    def reset_layout(self) -> None:
        self._layouts.reset()
        self.editor_grid.close_all()
        self.inspector.show_placeholder("Connect a session and select a node in the address space.")
        self._open_activity(DEFAULT_ACTIVITY, persist=False)
        self.save_layout()
        self._set_status("Layout reset to the default.")

    def _apply_default_layout(self) -> None:
        name = self._settings.last_layout or DEFAULT_LAYOUT_NAME
        document = self._layouts.get(name) or self._layouts.get(DEFAULT_LAYOUT_NAME)
        if document is not None:
            self.apply_layout(document)

    # -- misc -------------------------------------------------------------
    def dock_for(self, dock_id: str) -> QDockWidget | None:
        return self._docks.get(dock_id)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _on_about(self) -> None:
        QMessageBox.information(
            self,
            "About OPC UA Workbench",
            f"OPC UA Workbench {__version__}\n\n"
            "Browse and inspect an OPC UA address space with an honest client.\n\n"
            f"{GUARDED_SURFACE_NOTE}",
        )

    def shutdown(self) -> None:
        if self._shut_down:
            return
        self._shut_down = True
        for pages in list(self._session_pages.values()):
            for page in list(pages.values()):
                close = getattr(page, "shutdown", None)
                if callable(close):
                    close()
        if self._export_page is not None:
            self._export_page.shutdown()
        if self._server_page is not None:
            self._server_page.shutdown()
        if self._monitor_page is not None:
            self._monitor_page.shutdown()
        if self._events_page is not None:
            self._events_page.shutdown()
        if self._condition_page is not None:
            self._condition_page.shutdown()
        if self._history_page is not None:
            self._history_page.shutdown()
        if self._checks_page is not None:
            self._checks_page.shutdown()
        for page in self._pages.values():
            close = getattr(page, "shutdown", None)
            if callable(close):
                close()
        self.log_panel.shutdown()
        document = self.capture_layout()
        try:
            # Exit path: one small atomic write after the window is closing. A
            # failure here must never prevent the application from exiting.
            self._layouts.save(document, valid_dock_ids=DOCK_IDS)
            self._settings.save()
        except Exception as exc:  # pragma: no cover - exit path
            _logger.warning("Saving the window state on exit failed: %s", exc)
