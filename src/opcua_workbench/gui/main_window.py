"""The workbench window shell.

Layout model (the docking workbench):

* a VS Code-like **activity bar** on the left switches the visible page;
* the central area is the :class:`EditorGridController`: splitter panes of
  tabbed :class:`SessionWorkspace` editors (one independent OPC UA session
  each), so two sessions can sit side by side, plus the window-level pages
  (**All monitors**, **Compare**, **Logs & reports**);
* the **Inspector** and **Log** are real ``QDockWidget``s, floatable and
  closable, so the operator can rearrange them. The Inspector follows the
  active session; the Log is the application's own;
* the status bar shows the active session's state.

The window owns no OPC UA state: every session's service comes from the
composition root (``session.open_session_context``), and the pages talk to it
through the shared runner. Hiding a dock, switching a page or switching a
session never touches any session — that is an explicit test.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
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
from ..layouts import LayoutStore, NamedLayout, sanitize_name
from ..operator_text import layout_applied_text, layout_panes_text, layout_recovery_text
from ..project import PROJECT_FILE_FILTER, PROJECT_SUFFIX, ProjectFile
from ..session import open_session_context
from ..shortcuts import CommandRegistry, page_jump_specs, standard_registry
from .async_runner import AsyncRunner
from .command_palette import CommandPalette
from .dock_registry import DockRegistry
from .editor_grid import EditorGridController
from .elided_label import ElidedLabel
from .focus import FocusMemory, first_focusable
from .session_workspace import SESSION_PAGES, SessionWorkspace
from .settings_dialog import SettingsDialog
from .tab_notice import apply_notices
from .tabs.compare_tab import CompareTab
from .tabs.inspector_tab import InspectorDock
from .tabs.log_tab import LogDock
from .tabs.logs_tab import LogsTab
from .tabs.recordings_tab import RecordingsTab
from .tabs.unified_monitor_tab import UnifiedMonitorTab
from .theme import THEME_MODES, apply_theme

_logger = logging.getLogger(__name__)

#: Window-level pages, registered after the session pages in the activity bar.
_WINDOW_PAGES: tuple[tuple[str, str], ...] = (
    ("monitors", "All monitors"),
    ("compare", "Compare"),
    ("logs", "Logs & reports"),
    ("recordings", "Recordings"),
)

#: (page id, button glyph) for every activity-bar button, in display order.
#: Glyphs are text so the app needs no icon assets; the tooltip carries the name.
_GLYPHS = {
    "connection": "⚭",
    "server": "📊",
    "browser": "🗂",
    "monitor": "📈",
    "events": "🔔",
    "history": "🕒",
    "write": "✎",
    "tests": "✔",
    "sequences": "⛓",
    "export": "⤓",
    "recording": "⏺",
    "monitors": "☰",
    "compare": "⇄",
    "logs": "📝",
    "recordings": "🗄",
}


class MainWindow(QMainWindow):
    """The workbench window: activity bar + editor grid + docks."""

    def __init__(
        self,
        runner: AsyncRunner,
        service,
        settings: AppSettings,
        trust_store=None,
        layout_store: LayoutStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._settings = settings
        # New sessions reuse the same trust store, so a certificate approved in one
        # session is trusted in all of them.
        self._trust_store = trust_store if trust_store is not None else service.trust_store
        # Named window layouts are machine-local UI state: they live in the
        # config directory next to settings.json and never inside a project file.
        self.layout_store = layout_store if layout_store is not None else LayoutStore()
        self._session_counter = 0
        self._shut_down = False
        #: Focus memory for the window-level pages (the sessions keep their own).
        self._focus = FocusMemory()

        self.setWindowTitle(f"OPC UA Workbench {__version__}")
        self.setMinimumSize(900, 600)
        self.resize(*self._initial_window_size())

        # Window-level pages. They own no client: the unified monitor only
        # observes, and Compare downloads through the selected sessions' services.
        self.unified_monitor_page = UnifiedMonitorTab(self)
        self.compare_page = CompareTab(runner, settings, self)
        self.logs_page = LogsTab(runner, self)
        # The recordings library owns no client and no session: it opens saved
        # recording files read-only and analyses them offline.
        self.recordings_page = RecordingsTab(runner, settings, self)
        #: Compatibility aliases (pre-rename callers and the File menu).
        self.logs_tab = self.logs_page
        self.unified_monitor_tab = self.unified_monitor_page

        self.inspector_dock = InspectorDock(runner, service, self)
        self.log_dock = LogDock(self)

        self.workspaces: list[SessionWorkspace] = []

        #: The command registry the menus, the palette and the conflict report
        #: all consume. Each id is bound to a window handler as the menus build.
        #: The Alt+1..9 page jumps are built from the page list here so the
        #: conflict report and the palette see exactly the keys the bar offers.
        self.commands: CommandRegistry = standard_registry()
        self._page_jump_ids: list[str] = []
        for spec in page_jump_specs(self._all_page_ids()):
            self.commands.register(spec)
            self._page_jump_ids.append(spec.command_id)
        self._actions: dict[str, QAction] = {}
        self._command_palette: CommandPalette | None = None
        self._settings_dialog: SettingsDialog | None = None

        self._build_ui()
        self.dock_registry = DockRegistry(self)
        self.dock_registry.register("inspector", "Inspector", self.inspector_dock)
        self.dock_registry.register("log", "Log", self.log_dock)
        self._build_menus()
        self._report_shortcut_conflicts()
        self._wire_window()

        self.add_session(service)
        self._apply_show_descriptions()
        self._prepare_layouts()
        _logger.info("OPC UA Workbench %s started", __version__)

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

    def _clamp_into_available_geometry(self) -> None:
        """Keep the window on a screen that exists (multi-monitor honesty).

        A saved layout or a restored geometry can name a position on a monitor
        that is no longer connected. The window is then moved into the
        available geometry of the screen that now owns its centre, clamped so
        the title bar and the status bar stay reachable. The 900 × 600 minimum
        is never broken: on a screen too small for it the window keeps its
        minimum and sits at the available geometry's origin.
        """
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return
        screens = app.screens()
        if not screens:
            return
        frame = self.frameGeometry()
        centre = frame.center()
        for screen in screens:
            if screen.availableGeometry().contains(centre):
                return  # the window already sits on a live screen
        # No screen owns the centre: land on the primary screen, clamped inside.
        available = screens[0].availableGeometry()
        position = self.pos()
        x = max(available.left(), min(position.x(), available.right() - self.width() + 1))
        y = max(available.top(), min(position.y(), available.bottom() - self.height() + 1))
        if self.width() > available.width() or self.height() > available.height():
            x, y = available.left(), available.top()
        if (x, y) != (position.x(), position.y()):
            self.move(x, y)
            _logger.info("Moved the window into the available geometry of the primary screen.")

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        self._clamp_into_available_geometry()

    def _build_ui(self) -> None:
        central = QWidget(self)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Activity bar. The buttons are glyph-only, so each carries an accessible
        # name equal to its tooltip — a screen reader must never read a glyph.
        bar = QFrame(central)
        bar.setObjectName("activityBar")
        bar.setAccessibleName("Activity bar")
        bar.setFixedWidth(48)
        bar_layout = QVBoxLayout(bar)
        bar_layout.setContentsMargins(0, 0, 0, 0)
        bar_layout.setSpacing(0)
        self._page_buttons: dict[str, QPushButton] = {}
        self._page_group = QButtonGroup(self)
        self._page_group.setExclusive(True)
        for index, (page_id, name) in enumerate(self._all_page_ids()):
            button = QPushButton(_GLYPHS.get(page_id, "?"))
            button.setObjectName("activityButton")
            button.setCheckable(True)
            button.setToolTip(name)
            button.setAccessibleName(name)
            button.setAccessibleDescription(
                f"Show the {name} page." + (f" Shortcut: Alt+{index + 1}." if index < 9 else "")
            )
            button.clicked.connect(lambda _checked=False, pid=page_id: self._show_page(pid))
            self._page_group.addButton(button)
            self._page_buttons[page_id] = button
            bar_layout.addWidget(button)
        bar_layout.addStretch(1)
        root.addWidget(bar)
        self._activity_bar = bar

        # Central area: the editor grid (splitter panes of tabbed session
        # editors) plus the window-level pages. The grid owns arrangement only;
        # closing a tab is routed back to close_session by the window.
        self.editor_grid = EditorGridController(central)
        self.stack = QStackedWidget(central)
        self.stack.addWidget(self.editor_grid)  # index 0: the session editors
        self._window_pages: dict[str, QWidget] = {
            "monitors": self.unified_monitor_page,
            "compare": self.compare_page,
            "logs": self.logs_page,
            "recordings": self.recordings_page,
        }
        for page in self._window_pages.values():
            self.stack.addWidget(page)
        root.addWidget(self.stack, 1)

        self.setCentralWidget(central)

        # Docks. Their accessible names match the registry titles so a screen
        # reader announces the panel, not an empty title bar.
        self.inspector_dock.setAccessibleName("Inspector")
        self.log_dock.setAccessibleName("Log")
        self.addDockWidget(Qt.RightDockWidgetArea, self.inspector_dock)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.log_dock)
        self.inspector_dock.setMinimumWidth(320)

        # Status bar. The message is an ElidedLabel: a long sentence (a layout
        # report, a project path) must never clip mid-word when the window is
        # narrow — it elides and the full text stays in the tooltip and text().
        self.status_message = ElidedLabel("Ready.")
        self.status_message.setAccessibleName("Status message")
        self.statusBar().addWidget(self.status_message, 1)
        self.session_label = QLabel("no session")
        self.session_label.setAccessibleName("Active session")
        self.statusBar().addPermanentWidget(self.session_label)

    def _all_page_ids(self) -> tuple[tuple[str, str], ...]:
        return tuple(SESSION_PAGES) + _WINDOW_PAGES

    # -- commands ------------------------------------------------------------
    def _command_action(self, command_id: str, menu, text: str | None = None) -> QAction:
        """Build one menu action from the command registry and bind its handler.

        The action's text, shortcut and checkability come from the registry
        spec; the handler is the window's own method. The palette and the
        conflict report see exactly what the menu offers because they all read
        the same registry.
        """
        command = self.commands.get(command_id)
        if command is None:  # pragma: no cover - a registry entry was removed
            raise KeyError(f"unknown command '{command_id}'")
        spec = command.spec
        action = QAction(text or spec.title, self)
        if spec.shortcut:
            action.setShortcut(QKeySequence(spec.shortcut))
        if spec.description:
            action.setToolTip(spec.description)
        if spec.checkable:
            action.setCheckable(True)
        if spec.toggle:
            # The checked state *is* the setting: the toggled signal applies it.
            action.toggled.connect(
                lambda checked, cid=command_id: self._on_toggle_command(cid, checked)
            )
        else:
            action.triggered.connect(
                lambda _checked=False, cid=command_id: self.commands.trigger(cid)
            )
        self._actions[command_id] = action
        menu.addAction(action)
        return action

    def _on_toggle_command(self, command_id: str, checked: bool) -> None:
        command = self.commands.get(command_id)
        if command is None:  # pragma: no cover - a registry entry was removed
            return
        self.commands.set_checked(command_id, bool(checked))
        if command.handler is not None:
            command.handler(bool(checked))

    def _bind_commands(self) -> None:
        """Bind every registry id to its window handler."""
        bindings: dict[str, object] = {
            "session.new": lambda: self.add_session(),
            "session.close": self._close_active_session,
            "session.next": lambda: self.step_session(1),
            "session.previous": lambda: self.step_session(-1),
            "project.open": self._on_open_project,
            "project.save": self._on_save_project,
            "recording.start": self._command_start_recording,
            "recording.stop": self._command_stop_recording,
            "recording.open": lambda: self._show_page("recordings"),
            "view.page.next": lambda: self.step_page(1),
            "view.page.previous": lambda: self.step_page(-1),
            "view.focus.cycle": self._focus_next_area,
            "view.descriptions": self._on_show_descriptions_toggled,
            "editor.split": self._split_active_editor,
            "editor.orientation": self._toggle_split_orientation,
            "editor.focus.next": self._focus_next_pane,
            "editor.close": self._close_active_session,
            "layout.save": self._save_layout_as,
            "layout.reset": lambda: self._apply_layout("Default"),
            "window.theme.light": lambda: self._apply_theme_mode("light"),
            "window.theme.dark": lambda: self._apply_theme_mode("dark"),
            "window.theme.system": lambda: self._apply_theme_mode("system"),
            "window.settings": self._show_settings,
            "window.palette": self._show_command_palette,
            "window.about": self._show_about,
            "window.exit": self.close,
        }
        for command_id, handler in bindings.items():
            self.commands.bind(command_id, handler)  # type: ignore[arg-type]
        # One handler per page jump, closing over its page id.
        for page_id in self._page_buttons:
            jump_id = f"view.page.jump.{page_id}"
            if self.commands.get(jump_id) is not None:
                self.commands.bind(jump_id, lambda pid=page_id: self._show_page(pid))  # type: ignore[arg-type]

    # -- keyboard focus cycling --------------------------------------------
    def _focus_areas(self) -> list[QWidget]:
        """The keyboard areas F6 walks: activity bar, editors, then the docks.

        Hidden docks are skipped, so the cycle never lands on a panel the
        operator closed. The list is rebuilt each press because docks are shown
        and hidden at runtime.
        """
        areas: list[QWidget] = [self._activity_bar]
        areas.append(self.editor_grid if self.stack.currentWidget() is self.editor_grid else self.stack)
        for panel_id in ("inspector", "log"):
            dock = self.dock_registry.dock(panel_id)
            if dock is not None and not dock.isHidden():
                areas.append(dock)
        return areas

    def _focus_next_area(self) -> None:
        """F6: move the keyboard to the next area (bar -> editors -> docks -> bar)."""
        areas = self._focus_areas()
        if not areas:
            return
        focused = self.focusWidget()
        position = -1
        if focused is not None:
            for index, area in enumerate(areas):
                if area is focused or area.isAncestorOf(focused):
                    position = index
                    break
        target = areas[(position + 1) % len(areas)]
        landing = first_focusable(target)
        if landing is not None:
            landing.setFocus(Qt.FocusReason.OtherFocusReason)
            self._on_message(f"Focus: {target.accessibleName() or target.objectName()}.", 2500)

    def _report_shortcut_conflicts(self) -> None:
        """Say out loud when two commands share a chord; never rebind silently."""
        conflicts = self.commands.conflicts()
        if not conflicts:
            return
        lines = [
            f"{chord}: {', '.join(ids)}" for chord, ids in conflicts
        ]
        message = "Shortcut conflicts (reported, not fixed): " + "; ".join(lines)
        _logger.warning("%s", message)
        self._on_message(message, 8000)

    def _show_command_palette(self) -> None:
        if self._command_palette is None:
            self._command_palette = CommandPalette(self.commands, self)
            self._command_palette.command_requested.connect(self._on_palette_command)
        self._command_palette.show_filtered()

    def _on_palette_command(self, command_id: str) -> None:
        command = self.commands.get(command_id)
        if command is not None and command.spec.toggle:
            # A switch command: toggling the menu action applies the setting.
            action = self._actions.get(command_id)
            if action is not None:
                action.toggle()
                return
        if not self.commands.trigger(command_id):
            self._on_message(f"Command '{command_id}' is not available right now.", 4000)

    def _show_settings(self) -> None:
        """Open the settings editor. Opening it performs no device activity."""
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.raise_()
            self._settings_dialog.activateWindow()
            return
        self._settings_dialog = SettingsDialog(self._settings, self)
        self._settings_dialog.settings_applied.connect(self._on_settings_applied)
        self._settings_dialog.show()

    def _on_settings_applied(self, changed: list) -> None:
        """Re-apply the settings whose effect lives in the window, not on disk."""
        if "theme" in changed:
            self._apply_theme_mode(self._settings.theme, persist=False)
        if "show_tab_descriptions" in changed:
            self._apply_show_descriptions()
        if "guarded_operations_enabled" in changed:
            # The guarded pages follow the master enable live: the shared
            # AppSettings object already holds the new value, each page only has
            # to re-apply it to its buttons and its banner.
            for workspace in self.workspaces:
                workspace.write_page.refresh_master_enable()
                workspace.sequences_page.refresh_master_enable()
                workspace.events_page.refresh_master_enable()
                workspace.history_page.refresh_master_enable()
                workspace.tests_page.refresh_master_enable()
        if "log_level" in changed:
            self._on_message(
                f"Log level '{self._settings.log_level}' takes effect on the next start.", 6000
            )

    def _build_menus(self) -> None:
        self._bind_commands()

        file_menu = self.menuBar().addMenu("&File")
        self._command_action("project.open", file_menu, text="&Open project\u2026")
        self._command_action("project.save", file_menu, text="&Save project\u2026")
        file_menu.addSeparator()
        self._command_action("window.exit", file_menu, text="E&xit")

        session_menu = self.menuBar().addMenu("&Session")
        self._command_action("session.new", session_menu, text="&New session")
        self._command_action("session.close", session_menu, text="&Close session")

        recording_menu = self.menuBar().addMenu("&Recording")
        self._command_action("recording.start", recording_menu, text="&Start recording\u2026")
        self._command_action("recording.stop", recording_menu, text="&Stop recording")
        recording_menu.addSeparator()
        self._command_action("recording.open", recording_menu, text="Open &recordings\u2026")

        view_menu = self.menuBar().addMenu("&View")
        self.next_page_action = self._command_action("view.page.next", view_menu)
        self.previous_page_action = self._command_action("view.page.previous", view_menu)
        self.next_session_action = self._command_action("session.next", view_menu)
        self.previous_session_action = self._command_action("session.previous", view_menu)
        view_menu.addSeparator()
        self.split_editor_action = self._command_action("editor.split", view_menu)
        self.toggle_orientation_action = self._command_action("editor.orientation", view_menu)
        self.focus_next_pane_action = self._command_action("editor.focus.next", view_menu)
        self.close_editor_action = self._command_action("editor.close", view_menu)
        view_menu.addSeparator()
        self.show_descriptions_action = self._command_action("view.descriptions", view_menu)
        self.show_descriptions_action.blockSignals(True)
        self.show_descriptions_action.setChecked(self._settings.show_tab_descriptions)
        self.show_descriptions_action.blockSignals(False)
        self.commands.set_checked("view.descriptions", self._settings.show_tab_descriptions)
        view_menu.addSeparator()
        #: One row per page, built from the registry so the Alt+N shortcut, the
        #: palette entry and the conflict report all describe the same command.
        self._page_jump_actions: dict[str, QAction] = {}
        for page_id, name in self._all_page_ids():
            jump_id = f"view.page.jump.{page_id}"
            if self.commands.get(jump_id) is not None:
                self._page_jump_actions[page_id] = self._command_action(jump_id, view_menu, text=name)
            else:  # a page beyond Alt+9 (Recording, the window pages) keeps a plain row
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
        self._build_layout_menu(view_menu)
        view_menu.addSeparator()
        theme_menu = view_menu.addMenu("Appearance")
        self._theme_actions = theme_menu
        for mode in THEME_MODES:
            self._command_action(f"window.theme.{mode}", theme_menu, text=mode.capitalize())
        view_menu.addSeparator()
        self._command_action("window.palette", view_menu, text="Command palette\u2026")
        self._command_action("window.settings", view_menu, text="Settings\u2026")

        help_menu = self.menuBar().addMenu("&Help")
        self._command_action("window.about", help_menu, text="&About")

    def _build_layout_menu(self, view_menu) -> None:
        """The named-layout menu: apply, save, remove and reset the arrangement.

        Layouts are the window's arrangement only. Applying one moves panels and
        the window; it never connects, disconnects or subscribes anything.
        """
        layout_menu = view_menu.addMenu("Layouts")
        self._layout_menu = layout_menu
        layout_menu.aboutToShow.connect(self._rebuild_layout_menu)
        self.save_layout_action = QAction("Save current layout\u2026", self)
        self.save_layout_action.triggered.connect(lambda _checked=False: self._save_layout_as())
        layout_menu.addAction(self.save_layout_action)
        reset_action = QAction("Reset to default layout", self)
        reset_action.triggered.connect(lambda _checked=False: self._apply_layout("Default"))
        layout_menu.addAction(reset_action)

    def _rebuild_layout_menu(self) -> None:
        """Rebuild the apply/remove entries each time the menu opens."""
        menu = self._layout_menu
        # Drop everything after the two fixed actions (Save, Reset) added at build.
        for action in list(menu.actions())[2:]:
            menu.removeAction(action)
        names = self.layout_store.names()
        if not names:
            return
        menu.addSeparator()
        for name in names:
            action = QAction(name, self)
            action.setCheckable(True)
            action.setChecked(self._settings.active_layout == name)
            action.triggered.connect(lambda _checked=False, n=name: self._apply_layout(n))
            menu.addAction(action)
        menu.addSeparator()
        for name in names:
            remove = QAction(f"Remove '{name}'", self)
            remove.triggered.connect(lambda _checked=False, n=name: self._remove_layout(n))
            menu.addAction(remove)

    # -- named layouts -----------------------------------------------------
    def _prepare_layouts(self) -> None:
        """Load the layout set, seed the factory Default, and apply the active one.

        A corrupt or newer layouts file is reported through the status bar via
        ``layout_recovery_text`` — the operator is told the window fell back,
        never silently reset.
        """
        document = self.layout_store.load()
        if document.problems:
            _logger.warning("%s", layout_recovery_text(document.problems))
        if self.layout_store.get("Default") is None:
            # Capture the factory arrangement once so "Reset" has something to
            # return to and the Default entry is a real layout, not a special case.
            self.layout_store.put(self._capture_layout("Default"))
            self.layout_store.save()
        # Drop panel entries this build no longer has, so applying a layout can
        # never resurrect a panel that no longer exists.
        dropped = self.layout_store.prune(self.dock_registry.panel_ids())
        if dropped:
            _logger.info("Dropped stale layout panel entries: %s", ", ".join(dropped))
        active = self._settings.active_layout
        if self.layout_store.get(active) is None:
            active = "Default"
        self._apply_layout(active, startup=True)

    def _capture_layout(self, name: str) -> NamedLayout:
        """One layout record: the docks (through the registry) plus the pane shape.

        The grid's own capture is merged here so a layout is still saved and
        restored through exactly one door; the grid never calls Qt's state API.
        Which session sits in which pane is deliberately not recorded.
        """
        layout = self.dock_registry.capture(name)
        layout.panes = self.editor_grid.capture_panes()
        return layout

    def _apply_layout(self, name: str, startup: bool = False) -> None:
        layout = self.layout_store.get(name)
        if layout is None:
            self._on_message(f"No saved layout named '{name}'.", 4000)
            return
        restored, unknown = self.dock_registry.apply(layout)
        panes_note = ""
        if layout.panes is not None:
            applied = self.editor_grid.apply_panes(layout.panes)
            panes_note = layout_panes_text(
                applied, len(layout.panes.sizes), self.editor_grid.group_count()
            )
        self._settings.active_layout = name
        self._settings.save()
        # A layout restore moves panels around; the caret returns to where the
        # operator left it on the visible page rather than to the tab order's start.
        if self.stack.currentWidget() is self.editor_grid:
            self.workspace.restore_focus()
        else:
            current = self.current_page_id()
            page = self._window_pages.get(current)
            if page is not None:
                self._focus.restore(current, page)
        self._on_message(layout_applied_text(name, restored, unknown, panes_note), 5000)
        if not startup:
            _logger.info("Applied layout '%s' (%d panel(s), %d unknown).", name, restored, len(unknown))

    def _save_layout_as(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, accepted = QInputDialog.getText(
            self, "Save layout", "Name for this window layout:", text="My layout"
        )
        if not accepted:
            return
        name = sanitize_name(name)
        if not name:
            self._on_message("A layout needs a name.", 4000)
            return
        evicted = self.layout_store.put(self._capture_layout(name))
        self.layout_store.save()
        self._settings.active_layout = name
        self._settings.save()
        message = f"Layout '{name}' saved."
        if evicted:
            message = f"{message} {evicted}"
        self._on_message(message, 5000)
        _logger.info("Saved layout '%s'", name)

    def _remove_layout(self, name: str) -> None:
        if name == "Default":
            self._on_message("The default layout cannot be removed.", 4000)
            return
        if self.layout_store.remove(name):
            self.layout_store.save()
            if self._settings.active_layout == name:
                self._settings.active_layout = "Default"
                self._settings.save()
            self._on_message(f"Layout '{name}' removed.", 4000)

    def _wire_window(self) -> None:
        self.compare_page.message.connect(self._on_compare_message)
        self.compare_page.report.connect(self._on_compare_report)
        # The grid owns arrangement only: closing a tab is a request, and the
        # window decides what closing a session means. A pane/tab change moves
        # the Inspector, status bar and page buttons with it.
        self.editor_grid.editor_close_requested.connect(self._on_editor_close_requested)
        self.editor_grid.current_editor_changed.connect(self._on_current_editor_changed)

    # -- editor grid commands ------------------------------------------------
    def _on_editor_close_requested(self, editor: QWidget) -> None:
        if isinstance(editor, SessionWorkspace):
            self.close_session(editor)

    def _on_current_editor_changed(self, editor: object) -> None:
        if self.stack.currentWidget() is not self.editor_grid:
            return  # a window-level page is visible; it follows nothing
        if isinstance(editor, SessionWorkspace):
            self.inspector_dock.set_service(editor.service)
            self.inspector_dock.panel.set_connected(editor.chip_state == "connected", editor.connection)
            self.inspector_dock.panel.set_target(editor.browser_page.current_node_id())
            self._refresh_status(editor)
            self._sync_page_button(editor.current_page_id())

    def _split_active_editor(self) -> None:
        if self.stack.currentWidget() is not self.editor_grid:
            self.stack.setCurrentWidget(self.editor_grid)
        if self.editor_grid.split_right():
            self._on_message("Editor split into a second pane.", 3000)
        else:
            self._on_message("Nothing to split: the pane holds one editor.", 4000)

    def _toggle_split_orientation(self) -> None:
        horizontal = self.editor_grid.toggle_orientation()
        self._on_message(f"Panes arranged {'side by side' if horizontal else 'above each other'}.", 3000)

    def _focus_next_pane(self) -> None:
        if self.stack.currentWidget() is not self.editor_grid:
            self.stack.setCurrentWidget(self.editor_grid)
        if not self.editor_grid.focus_next_group():
            self._on_message("There is only one pane to focus.", 3000)

    # -- sessions ----------------------------------------------------------
    def add_session(self, service=None) -> SessionWorkspace:
        """Open a new, independent session (connecting to the same server twice is fine).

        The session graph always comes from the composition root — the GUI never
        constructs an ``OpcUaService`` or a ``RecordingStore`` itself. When a
        service is passed in (tests, embedding), it is used as-is and only the
        recorder comes from a fresh context. Building a session performs no
        network I/O and creates no recording file.
        """
        self._session_counter += 1
        # The recording writer honours the persisted recording settings: the
        # folder it writes to and the queue/batch/flush bounds the writer obeys.
        context = open_session_context(
            self._trust_store,
            recording_directory=self._settings.recording_directory,
        )
        session_service = service if service is not None else context.service
        workspace = SessionWorkspace(
            self._runner,
            session_service,
            self._settings,
            name=f"Session {self._session_counter}",
            recording=context.recording,
        )
        workspace.changed.connect(self._on_workspace_changed)
        workspace.message.connect(self._on_message)
        workspace.report.connect(self._on_workspace_report)
        workspace.page_changed.connect(self._on_workspace_page_changed)
        workspace.selection_changed.connect(
            lambda node_id, source=workspace: self._on_workspace_selection(source, node_id)
        )
        workspace.set_verbose_notices(self._settings.show_tab_descriptions)
        self.workspaces.append(workspace)
        self.editor_grid.add_editor(workspace, workspace.title)
        self.unified_monitor_page.register(workspace, workspace.title, workspace.monitor_page)
        self._refresh_compare_sessions()
        self._activate_workspace(workspace)
        _logger.info("Opened a new session")
        return workspace

    def close_session(self, workspace: SessionWorkspace) -> None:
        """Close one session: stop its UI work and release only its client."""
        if workspace not in self.workspaces:
            return
        self._discard_workspace(workspace)
        _logger.info("Closed a session")
        if not self.workspaces:
            self.add_session()
        else:
            self._activate_workspace(self.workspaces[0])

    def _close_active_session(self) -> None:
        active = self.active_workspace
        if active is not None:
            self.close_session(active)

    def _discard_workspace(self, workspace: SessionWorkspace) -> None:
        """Remove one session and release its client (never adds a replacement)."""
        if workspace not in self.workspaces:
            return
        if workspace.service.is_connected:
            # Best effort: the client is released inside the loop; the page is gone
            # immediately and no other session is touched.
            self._runner.submit(
                workspace.service.disconnect,
                on_error=lambda message: _logger.warning("Closing the session reported: %s", message),
            )
        workspace.shutdown()
        # Flush this session's recorder while it is still owned: the writer was
        # asked to stop in shutdown(), so this join is short and bounded, and it
        # is the last chance to commit the final batch and checkpoint the WAL.
        recorder = workspace.recording
        if recorder is not None:
            try:
                recorder.close(timeout=2.0)
            except Exception as exc:  # noqa: BLE001 - a broken recorder must not block closing
                _logger.warning("Closing the session recording reported: %s", exc)
        self.unified_monitor_page.unregister(workspace)
        self.editor_grid.remove_editor(workspace)
        self.workspaces.remove(workspace)
        self._refresh_compare_sessions()
        workspace.deleteLater()

    @property
    def active_workspace(self) -> SessionWorkspace | None:
        current = self.editor_grid.current_editor()
        return current if isinstance(current, SessionWorkspace) else None

    @property
    def workspace(self) -> SessionWorkspace:
        """The session the window is acting on (the active one, else the first)."""
        active = self.active_workspace
        if active is not None:
            return active
        if not self.workspaces:  # pragma: no cover - close_session always keeps one
            raise RuntimeError("the window has no session")
        return self.workspaces[0]

    @property
    def services(self) -> list:
        """Every session's service, in session order (the shell releases them)."""
        return [workspace.service for workspace in self.workspaces]

    @property
    def recordings(self) -> list:
        """Every session's recording writer, in session order.

        The shutdown path (``gui/app.py``, ``gui_support.close_window``) closes
        each of these — flush, checkpoint, close — after ``window.shutdown()``
        and before the worker loop stops.
        """
        return [
            recorder
            for recorder in (workspace.recording for workspace in self.workspaces)
            if recorder is not None
        ]

    # -- recording commands -------------------------------------------------
    def _command_start_recording(self) -> None:
        """Start the active session's recording through its own page.

        The page owns the start (it runs the blocking open on the executor and
        reports the honest started sentence); the command only routes to the
        active session and shows its Recording page so the operator sees the
        status line change.
        """
        workspace = self.active_workspace or (self.workspaces[0] if self.workspaces else None)
        if workspace is None:  # pragma: no cover - the window always has a session
            self._on_message("There is no session to record.", 4000)
            return
        self.show_tab(workspace.recording_page)
        workspace.recording_page.start_recording()

    def _command_stop_recording(self) -> None:
        """Stop the active session's recording through its own page."""
        workspace = self.active_workspace or (self.workspaces[0] if self.workspaces else None)
        if workspace is None:  # pragma: no cover - the window always has a session
            self._on_message("There is no session to record.", 4000)
            return
        self.show_tab(workspace.recording_page)
        workspace.recording_page.stop_recording()

    @property
    def service(self):
        """The active session's service (Compare treats the window as one workspace)."""
        return self.workspace.service

    def _activate_workspace(self, workspace: SessionWorkspace) -> None:
        if workspace not in self.workspaces:
            return
        if self.stack.currentWidget() in self._window_pages.values():
            self._focus.note(self.current_page_id(), self.focusWidget())
        self.editor_grid.show_editor(workspace)
        self.stack.setCurrentWidget(self.editor_grid)
        self.inspector_dock.set_service(workspace.service)
        self.inspector_dock.panel.set_connected(workspace.chip_state == "connected", workspace.connection)
        self._refresh_status(workspace)
        self._sync_page_button(workspace.current_page_id())
        workspace.restore_focus()

    # -- projects ----------------------------------------------------------
    def project_state(self) -> ProjectFile:
        """Everything a project file stores: the configuration of every session."""
        return ProjectFile(
            sessions=[workspace.project_state(name=workspace.title) for workspace in self.workspaces]
        )

    def save_project(self, path: str | Path) -> None:
        """Write the project to ``path`` on the runner's executor.

        The document is captured on the GUI thread (it is plain widget state); the
        blocking file write never runs in a widget slot.
        """
        project = self.project_state()
        target = Path(path)
        sessions = len(project.sessions)

        def write() -> str:
            project.save(target)
            return str(target)

        self._runner.submit_call(
            write,
            on_done=lambda text: self._on_project_saved(text, sessions),
            on_error=lambda message: self._on_project_failed("Saving the project", message),
        )

    def _on_project_saved(self, path_text: str, sessions: int) -> None:
        self._settings.last_project_path = path_text
        try:
            self._settings.save()
        except OSError as exc:  # pragma: no cover - depends on the profile directory
            _logger.warning("Remembering the project path failed: %s", exc)
        self.logs_page.append_report(f"Project saved: {path_text} ({sessions} session(s)).")
        self._on_message(f"Project saved to {path_text}.", 8000)

    def open_project(self, path: str | Path) -> None:
        """Read ``path`` on the runner's executor and replace the sessions with it.

        Loading performs no device activity: no connect, no subscribe, no send.
        """
        target = Path(path)
        self._runner.submit_call(
            ProjectFile.load,
            target,
            on_done=lambda project: self._apply_project(project, target),
            on_error=lambda message: self._on_project_failed(f"Opening {target}", message),
        )

    def _apply_project(self, project: ProjectFile, path: Path) -> None:
        for workspace in list(self.workspaces):
            self._discard_workspace(workspace)
        for session in project.sessions:
            workspace = self.add_session()
            workspace.apply_project_state(session)
            workspace.set_project_title(session.name)
        if self.workspaces:
            self._activate_workspace(self.workspaces[0])
        self._settings.last_project_path = str(path)
        try:
            self._settings.save()
        except OSError as exc:  # pragma: no cover - depends on the profile directory
            _logger.warning("Remembering the project path failed: %s", exc)
        self.logs_page.append_report(
            f"Project loaded: {len(project.sessions)} session(s) from {path}. Nothing is connected, "
            "subscribed or run; press Connect on a session to resume."
        )
        self._on_message("Project loaded. Press Connect on the session that should be used next.", 12000)

    def _on_project_failed(self, what: str, message: str) -> None:
        _logger.warning("%s failed: %s", what, message)
        self.logs_page.append_report(f"{what} failed: {message}")
        self._on_message(f"{what} failed: {message}", 12000)

    def _on_save_project(self) -> None:
        suggested = self._settings.last_project_path or f"workbench{PROJECT_SUFFIX}"
        path, _selected = QFileDialog.getSaveFileName(self, "Save project", suggested, PROJECT_FILE_FILTER)
        if path:
            self.save_project(path)

    def _on_open_project(self) -> None:
        start = self._settings.last_project_path or ""
        path, _selected = QFileDialog.getOpenFileName(self, "Open project", start, PROJECT_FILE_FILTER)
        if path:
            self.open_project(path)

    # -- compatibility accessors (the first session's pages) ---------------
    # The window is a shell; per-session state lives in the workspace. These
    # accessors keep single-session callers (and the test suite) working.
    @property
    def _service(self):
        return self.workspace.service

    @property
    def connection_page(self):
        return self.workspaces[0].connection_page

    @property
    def server_page(self):
        return self.workspaces[0].server_page

    @property
    def browser_page(self):
        return self.workspaces[0].browser_page

    @property
    def monitor_page(self):
        return self.workspaces[0].monitor_page

    @property
    def events_page(self):
        return self.workspaces[0].events_page

    @property
    def history_page(self):
        return self.workspaces[0].history_page

    @property
    def write_page(self):
        return self.workspaces[0].write_page

    @property
    def tests_page(self):
        return self.workspaces[0].tests_page

    @property
    def sequences_page(self):
        return self.workspaces[0].sequences_page

    @property
    def export_page(self):
        return self.workspaces[0].export_page

    # -- page switching ----------------------------------------------------
    def _show_page(self, page_id: str) -> None:
        window_page = self._window_pages.get(page_id)
        if window_page is not None:
            previous = self.current_page_id()
            if previous in self._window_pages and previous != page_id:
                self._focus.note(previous, self.focusWidget())
            self.stack.setCurrentWidget(window_page)
            self._focus.restore(page_id, window_page)
            self._sync_page_button(page_id)
            return
        workspace = self.active_workspace or (self.workspaces[0] if self.workspaces else None)
        if workspace is None:  # pragma: no cover - defensive
            return
        if self.stack.currentWidget() in self._window_pages.values():
            # Leaving a window-level page: remember where its caret was.
            self._focus.note(self.current_page_id(), self.focusWidget())
        if workspace.show_page(page_id):
            self.stack.setCurrentWidget(self.editor_grid)
            self._sync_page_button(page_id)

    def current_page_id(self) -> str:
        current = self.stack.currentWidget()
        for page_id, page in self._window_pages.items():
            if page is current:
                return page_id
        if current is self.editor_grid:
            return self.workspace.current_page_id()
        return ""

    def show_tab(self, widget: QWidget) -> None:
        """Make the page hosting ``widget`` visible (used by tests and any
        cross-page jump)."""
        if widget is None:
            return
        for page_id, page in self._window_pages.items():
            if page is widget or page.isAncestorOf(widget):
                self.stack.setCurrentWidget(page)
                self._sync_page_button(page_id)
                return
        for workspace in self.workspaces:
            if workspace.show_tab(widget):
                self._activate_workspace(workspace)
                return

    def step_page(self, step: int) -> None:
        """Next/previous page of the active session (wraps)."""
        if self.stack.currentWidget() is not self.editor_grid:
            self.stack.setCurrentWidget(self.editor_grid)
        self.workspace.step_page(step)

    def step_session(self, step: int) -> None:
        """Next/previous session (wraps); window-level pages are skipped.

        From a window-level page the pair continues at the first/last session,
        so the keys never strand the operator on a shared page.
        """
        if len(self.workspaces) < 2 or step == 0:
            return
        if self.stack.currentWidget() is self.editor_grid:
            current = self.active_workspace
            position = self.workspaces.index(current) + (1 if step > 0 else -1)
        else:  # a window-level page is visible: continue from the nearest session
            position = 0 if step > 0 else len(self.workspaces) - 1
        self._activate_workspace(self.workspaces[position % len(self.workspaces)])

    def _sync_page_button(self, page_id: str) -> None:
        button = self._page_buttons.get(page_id)
        if button is not None:
            button.setChecked(True)

    # -- workspace signals -------------------------------------------------
    def _on_workspace_changed(self, workspace: SessionWorkspace) -> None:
        if workspace is self.active_workspace:
            self._refresh_status(workspace)
            self.inspector_dock.panel.set_connected(
                workspace.chip_state == "connected", workspace.connection
            )
        self.unified_monitor_page.set_session_title(workspace, workspace.title)
        self.editor_grid.set_editor_label(workspace, workspace.title)
        self._refresh_compare_sessions()

    def _on_workspace_page_changed(self, page_id: str) -> None:
        if self.stack.currentWidget() is self.editor_grid:
            self._sync_page_button(page_id)

    def _on_workspace_selection(self, workspace: SessionWorkspace, node_id: str) -> None:
        # The Inspector is one dock: it follows the ACTIVE session's selection only.
        if workspace is self.active_workspace:
            self.inspector_dock.panel.set_target(node_id)

    def _on_workspace_report(self, text: str) -> None:
        _logger.info("%s", text)
        self.logs_page.append_report(text)

    def _on_message(self, text: str, _timeout_ms: int = 0) -> None:
        self.status_message.setText(text)

    def _refresh_status(self, workspace: SessionWorkspace) -> None:
        self.session_label.setText(workspace.server_text or "no session")
        self.session_label.setToolTip(workspace.describe())

    def _refresh_compare_sessions(self) -> None:
        self.compare_page.set_sessions([(workspace, workspace.title) for workspace in self.workspaces])

    # -- page descriptions -------------------------------------------------
    def _on_show_descriptions_toggled(self, verbose: bool) -> None:
        self._settings.show_tab_descriptions = bool(verbose)
        self._apply_show_descriptions()
        self._settings.save()

    def _apply_show_descriptions(self) -> None:
        verbose = bool(self._settings.show_tab_descriptions)
        self.show_descriptions_action.setChecked(verbose)
        for workspace in self.workspaces:
            workspace.set_verbose_notices(verbose)
        for page in self._window_pages.values():
            apply_notices(page, verbose)

    # -- comparison hand-offs ---------------------------------------------
    def _on_compare_message(self, text: str, _timeout_ms: int = 0) -> None:
        self.status_message.setText(text)

    def _on_compare_report(self, text: str) -> None:
        _logger.info("compare: %s", text)
        self.logs_page.append_report(f"[compare] {text}")

    # -- appearance --------------------------------------------------------
    def _apply_theme_mode(self, mode: str, persist: bool = True) -> None:
        from PySide6.QtWidgets import QApplication

        self._settings.theme = mode
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, mode)
        for action in self._theme_actions.actions():
            action.setChecked(action.text().lower() == mode)
        for action_mode in THEME_MODES:
            self.commands.set_checked(f"window.theme.{action_mode}", action_mode == mode)
        if persist:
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
        """Cancel page work and release the docks. Called before the loop stops.

        The services themselves are released by the caller inside the worker loop
        (see :func:`opcua_workbench.gui.app.main` and ``gui_support.close_window``).
        """
        if self._shut_down:
            return
        self._shut_down = True
        self._focus.clear()
        for workspace in self.workspaces:
            workspace.clear_focus_memory()
            workspace.shutdown()
        self.unified_monitor_page.shutdown()
        self.compare_page.shutdown()
        self.logs_page.shutdown()
        self.recordings_page.shutdown()
        self.inspector_dock.shutdown()
        self.log_dock.shutdown()
