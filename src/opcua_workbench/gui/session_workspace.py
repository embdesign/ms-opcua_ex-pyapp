"""One OPC UA session: its own service, connection state and eleven pages.

The window shell (:class:`~opcua_workbench.gui.main_window.MainWindow`) hosts any
number of these workspaces. Each workspace owns an independent
:class:`~opcua_workbench.opcua.client_service.OpcUaService`, so sessions never
share a client, namespace table, address space or live-monitor subscription —
including two sessions to the same server.

The workspace keeps the Qt wiring that used to live in ``MainWindow``: it builds
its own pages, reacts to its own connection page, and forwards only summaries
(title, chip state, status message, report text) to the shell. The shell never
touches a page directly; it goes through :attr:`MainWindow.workspace`.

A workspace performs no network I/O on construction: building one never
connects, subscribes or sends.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget

from ..config import AppSettings
from ..models import (
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_PASSED,
    ConnectionInfo,
)
from ..opcua.client_service import OpcUaService
from ..project import ProjectSession
from ..recording import RecordingStore, RecordingTap
from .async_runner import AsyncRunner
from .focus import FocusMemory
from .selection_marker import refresh_markers
from .tab_notice import apply_notices
from .tabs.browser_tab import BrowserTab
from .tabs.connection_tab import ConnectionPage
from .tabs.events_tab import EventsTab
from .tabs.export_tab import ExportTab
from .tabs.history_tab import HistoryTab
from .tabs.monitor_tab import MonitorTab
from .tabs.recording_tab import RecordingTab
from .tabs.sequences_tab import SequencesPage
from .tabs.server_tab import ServerTab
from .tabs.tests_tab import TestsTab
from .tabs.write_tab import WriteCallTab

_logger = logging.getLogger(__name__)

#: (page id, tooltip) in activity-bar order for the session pages. The window
#: shell adds the window-level pages (all monitors, compare, logs) around these.
#: The order follows an on-site walk of the device: connect, check the server,
#: browse, observe, events, history, act (write & call), verify, run (sequences),
#: report.
SESSION_PAGES: tuple[tuple[str, str], ...] = (
    ("connection", "Connection"),
    ("server", "Server"),
    ("browser", "Address space"),
    ("monitor", "Live monitor"),
    ("events", "Events"),
    ("history", "History"),
    ("write", "Write & call"),
    ("tests", "Tests"),
    ("sequences", "Sequences"),
    ("export", "Export"),
    ("recording", "Recording"),
)


class SessionWorkspace(QWidget):
    """Pages and connection state of exactly one OPC UA session."""

    #: Emitted (with ``self``) when the title, chip state or server label changed.
    changed = Signal(object)
    #: A short status-bar message (text, timeout in ms).
    message = Signal(str, int)
    #: An operational summary for the window's "Logs & reports" page.
    report = Signal(str)
    #: The visible page id changed (the shell syncs its activity bar).
    page_changed = Signal(str)
    #: The browser selection moved (the shell feeds the Inspector when active).
    selection_changed = Signal(str)

    def __init__(
        self,
        runner: AsyncRunner,
        service: OpcUaService,
        settings: AppSettings,
        *,
        name: str,
        recording: RecordingStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._service = service
        self._settings = settings
        self._title = name
        #: The session's recording writer, built by the composition root
        #: (``session.open_session_context``). ``None`` keeps the session
        #: recording-free; hiding or showing any page never changes it.
        self._recording = recording
        #: The capture tee the monitor and events pages install on their
        #: subscriptions. It records on the asyncio thread, before the GUI.
        self._recording_tap = (
            RecordingTap(recording, session_name=name) if recording is not None else None
        )
        self._chip_state = "disconnected"
        self._chip_text = "Disconnected"
        self._server_text = ""
        self._connection: ConnectionInfo | None = None
        #: Set by the shell: show every page description in full.
        self._verbose_notices = False
        #: Remembers the focused control per page so returning to a page returns
        #: the caret to where the operator left it (see gui/focus.py).
        self._focus = FocusMemory()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.stack = QStackedWidget(self)
        layout.addWidget(self.stack, 1)

        self.connection_page = ConnectionPage(runner, service, settings, self)
        self.server_page = ServerTab(runner, service, self)
        self.browser_page = BrowserTab(runner, service, self)
        # "Use browser selection" must read this session's tree, never the shell's
        # first-session compatibility property.
        self.monitor_page = MonitorTab(
            runner, service, self, recording_tap=self._recording_tap
        )
        self.events_page = EventsTab(
            runner,
            service,
            settings,
            selection_provider=self.browser_page.current_node_id,
            recording_tap=self._recording_tap,
            parent=self,
        )
        # A guarded page: one confirmed HistoryUpdate sits behind the master
        # enable; reading history, the trend and the export stay available while it
        # is off. It tees its updates to the session recording and builds/sends
        # nothing on construction.
        self.history_page = HistoryTab(
            runner,
            service,
            settings,
            selection_provider=self.browser_page.current_node_id,
            recording_tap=self._recording_tap,
            parent=self,
        )
        # The guarded page: every send sits behind the master enable and its own
        # confirmation. It reads the browser selection and tees its sends to the
        # session recording, but builds nothing and sends nothing on construction.
        self.write_page = WriteCallTab(
            runner,
            service,
            settings,
            selection_provider=self.browser_page.current_node_id,
            recording_tap=self._recording_tap,
            parent=self,
        )
        # The fourth guarded page: the optional guarded write / method-call
        # checks sit behind the master enable and their own confirmation; the
        # read-only suite always stays available. It tees a guarded run to the
        # session recording and builds/sends nothing on construction.
        self.tests_page = TestsTab(
            runner,
            service,
            settings,
            self,
            selection_provider=self.browser_page.current_node_id,
            recording_tap=self._recording_tap,
        )
        # The second guarded page: a run or a gate release sits behind the master
        # enable; a dry run always stays available and sends nothing. It tees its
        # runs to the session recording and builds/sends nothing on construction.
        self.sequences_page = SequencesPage(
            runner, service, settings, recording_tap=self._recording_tap, parent=self
        )
        self.export_page = ExportTab(
            runner, service, settings, self, selection_provider=self.browser_page.current_node_id
        )
        # The recording page drives and displays the session's writer. It is
        # deliberately **not** in ``_session_pages``: a disconnect must never
        # stop a recording, so the connection fan-out never touches it.
        self.recording_page = RecordingTab(
            runner,
            settings,
            recording,
            self,
            selection_provider=self.browser_page.current_node_id,
        )

        self._pages: dict[str, QWidget] = {
            "connection": self.connection_page,
            "server": self.server_page,
            "browser": self.browser_page,
            "monitor": self.monitor_page,
            "events": self.events_page,
            "history": self.history_page,
            "write": self.write_page,
            "tests": self.tests_page,
            "sequences": self.sequences_page,
            "export": self.export_page,
            "recording": self.recording_page,
        }
        for page in self._pages.values():
            self.stack.addWidget(page)

        self._wire()
        self.show_page("connection")

    # -- state consumed by the shell ---------------------------------------
    @property
    def service(self) -> OpcUaService:
        return self._service

    @property
    def recording(self) -> RecordingStore | None:
        """This session's recording writer (``None`` when recording is unavailable)."""
        return self._recording

    @property
    def recording_tap(self) -> RecordingTap | None:
        return self._recording_tap

    @property
    def title(self) -> str:
        return self._title

    @property
    def chip_state(self) -> str:
        """One of ``disconnected``, ``connected``, ``connecting``, ``error``."""
        return self._chip_state

    @property
    def chip_text(self) -> str:
        return self._chip_text

    @property
    def server_text(self) -> str:
        """The endpoint URL while connected, empty otherwise (the status bar shows it)."""
        return self._server_text

    @property
    def connection(self) -> ConnectionInfo | None:
        """The live connection info, or ``None`` while disconnected."""
        return self._connection

    # -- page descriptions -------------------------------------------------
    def set_verbose_notices(self, verbose: bool) -> None:
        """Show every page description in full (View menu), or keep it to one line."""
        self._verbose_notices = bool(verbose)
        for page in self._pages.values():
            apply_notices(page, self._verbose_notices)

    # -- page switching ----------------------------------------------------
    @property
    def focus_memory(self) -> FocusMemory:
        """The per-page focus memory (exposed for tests and the shell)."""
        return self._focus

    def _note_focus(self, page_id: str) -> None:
        """Record the focused control of the page that is about to be hidden.

        Only a control that actually lives inside the outgoing page counts; a
        focus that already sits elsewhere (a dock, a window-level page) must not
        overwrite the page's memory, so it is ignored and the last real focus is
        kept.
        """
        page = self._pages.get(page_id)
        focused = self.focusWidget()
        if page is not None and focused is not None and page.isAncestorOf(focused):
            self._focus.note(page_id, focused)

    def show_page(self, page_id: str) -> bool:
        """Select the page named ``page_id``; unknown or empty ids keep the current one.

        The outgoing page's focused control is remembered and the incoming
        page's is restored, so a page round-trip returns the caret to where it
        was (or to the page's first control on a first visit).
        """
        page = self._pages.get((page_id or "").strip())
        if page is None:
            return False
        previous = self.current_page_id()
        if previous == page_id:
            self.page_changed.emit(page_id)
            return True
        self._note_focus(previous)
        self.stack.setCurrentWidget(page)
        self._focus.restore(page_id, page)
        self.page_changed.emit(page_id)
        return True

    def current_page_id(self) -> str:
        for page_id, page in self._pages.items():
            if page is self.stack.currentWidget():
                return page_id
        return ""

    def restore_focus(self) -> bool:
        """Re-apply the current page's remembered focus (after a layout restore)."""
        page_id = self.current_page_id()
        page = self._pages.get(page_id)
        if page is None:
            return False
        return self._focus.restore(page_id, page)

    def step_page(self, step: int) -> None:
        """Move to the next/previous page of this session, wrapping around."""
        ids = list(self._pages)
        if len(ids) < 2 or step == 0:
            return
        current = self.current_page_id()
        index = ids.index(current) if current in ids else 0
        self.show_page(ids[(index + step) % len(ids)])

    def show_tab(self, widget: QWidget) -> bool:
        """Make the page hosting ``widget`` visible; return whether it was found."""
        if widget is None:
            return False
        for page_id, page in self._pages.items():
            if page is widget or page.isAncestorOf(widget):
                previous = self.current_page_id()
                if previous != page_id:
                    self._note_focus(previous)
                    self.stack.setCurrentWidget(page)
                    self._focus.restore(page_id, page)
                    self.page_changed.emit(page_id)
                return True
        return False

    def describe(self) -> str:
        """Tooltip text: endpoint, security, identity and session name."""
        info = self._connection
        if info is None:
            return f"{self._title}: not connected"
        return (
            f"{info.endpoint_url}\n"
            f"Security: {info.security_policy_label} / {info.security_mode}\n"
            f"Identity: {info.auth_mode}\n"
            f"Server: {info.server_application_name or 'unknown'}"
        )

    # -- wiring ------------------------------------------------------------
    def _wire(self) -> None:
        self.connection_page.connected.connect(self._on_connected)
        self.connection_page.disconnected.connect(self._on_disconnected)
        # The three loss signals have no other consumer: the recording is where a
        # dropped link, a background retry and a restored link leave their trace.
        self.connection_page.connection_lost.connect(self._on_connection_lost)
        self.connection_page.reconnect_started.connect(self._on_reconnect_started)
        self.connection_page.connection_restored.connect(self._on_connection_restored)
        self.browser_page.selection_changed.connect(self._on_selection_changed)
        # The address-space tree marks the nodes this session's monitor holds, and
        # the browser's toolbar hands work to the monitor and export pages.
        self.monitor_page.items_changed.connect(self._on_monitored_items_changed)
        self.browser_page.monitor_requested.connect(self._on_monitor_requested)
        self.browser_page.download_requested.connect(self._on_download_requested)
        self.export_page.snapshot_ready.connect(self._on_snapshot_ready)
        self.export_page.busy_changed.connect(self._on_export_busy)
        # Reports from the pages land in the window's log; the workspace prefixes
        # them with the session name so a merged view stays attributable.
        self.export_page.export_finished.connect(self._report)
        self.tests_page.report_ready.connect(self._report)
        self.events_page.report_ready.connect(self._report)
        self.sequences_page.report_ready.connect(self._report)
        # Operation audits: what the operator ran and how it ended, stored once
        # per press by the recording layer. The guarded-operation kind is
        # emitted once the guarded pages (Write & call, Sequences) land.
        self.tests_page.run_finished.connect(self._on_test_run_finished)
        self.events_page.condition_refreshed.connect(self._on_condition_refreshed)

    # -- recording hooks ----------------------------------------------------
    def _note_connection(self, state: str, *, previous: str | None = None, detail: str = "") -> None:
        if self._recording_tap is not None:
            self._recording_tap.note_connection(state, previous=previous, detail=detail, source="session")

    def _on_connection_lost(self) -> None:
        self._note_connection("connection_lost", previous="connected", detail="link dropped")

    def _on_reconnect_started(self) -> None:
        self._note_connection("reconnecting", previous="connected", detail="reconnect supervisor retrying")

    def _on_connection_restored(self) -> None:
        self._note_connection("connected", previous="reconnecting", detail="link restored")

    def _on_test_run_finished(self, run: Any) -> None:
        if self._recording_tap is None:
            return
        summary = run.summary()
        outcome = (
            STATUS_CANCELLED
            if run.cancelled
            else STATUS_FAILED
            if summary.get("failed", 0)
            else STATUS_PASSED
        )
        self._recording_tap.note_audit(
            "functional-tests",
            "functional-tests.run",
            outcome,
            detail=run.summary_text().replace("\n", " | "),
            authority="operator",
        )

    def _on_condition_refreshed(self, result: Any) -> None:
        if self._recording_tap is None:
            return
        self._recording_tap.note_audit(
            "condition-refresh",
            "ConditionRefresh",
            STATUS_PASSED if getattr(result, "ok", False) else STATUS_FAILED,
            target=str(getattr(result, "object_node_id", "") or ""),
            detail=str(getattr(result, "summary_text", lambda: "")()),
            authority="operator",
        )

    # -- cross-page hand-offs ---------------------------------------------
    def _on_monitored_items_changed(self) -> None:
        """Keep the address-space markers in sync with this session's monitor list."""
        self.browser_page.set_monitored_nodes(
            self.monitor_page.monitored_node_ids(),
            active=self.monitor_page.is_running,
        )

    def _on_selection_changed(self, node_id: str) -> None:
        """Every page's target marker re-checks itself when the selection moves."""
        refresh_markers(self)
        self.selection_changed.emit(node_id)

    def _on_monitor_requested(self, node_id: str) -> None:
        # Deliberately keep the current page so the operator can queue up more
        # nodes without losing their place in the address space.
        if self.monitor_page.add_node(node_id):
            self.message.emit(f"{node_id} added to the live monitor.", 5000)

    def _on_download_requested(self, node_id: str) -> None:
        self.export_page.set_selected_node(node_id)
        self.show_page("export")
        self.message.emit(f"Subtree {node_id} selected for download.", 5000)

    def _on_snapshot_ready(self, snapshot: Any) -> None:
        self.browser_page.set_snapshot(snapshot)
        self.message.emit(
            f"Download finished: {len(snapshot.nodes)} node(s), {len(snapshot.references)} reference(s).",
            8000,
        )

    def _on_export_busy(self, busy: bool) -> None:
        self.message.emit(f"{self._title}: downloading address space…" if busy else "", 0)

    # -- state helpers -----------------------------------------------------
    def _set_state(self, state: str, chip_text: str, server_text: str | None = None) -> None:
        self._chip_state = state
        self._chip_text = chip_text
        if server_text is not None:
            self._server_text = server_text
        self.changed.emit(self)

    def _set_title(self, title: str) -> None:
        if title == self._title:
            return
        self._title = title
        self.changed.emit(self)

    def set_project_title(self, title: str) -> None:
        """Use the project's own session name for the tab until a server name is known."""
        cleaned = (title or "").strip()
        if not cleaned or cleaned == self._title:
            return
        self._title = cleaned
        self.changed.emit(self)

    # -- project state -----------------------------------------------------
    def project_state(self, name: str | None = None) -> ProjectSession:
        """Capture this session's configuration and editor state for a project file.

        The Events and History pages are deliberately absent: their rows are live
        session state, like the monitor log itself. The sequence state records only
        the document path and the operator's inputs — opening a project never loads
        or runs a sequence.
        """
        return ProjectSession(
            name=(name or self._title).strip() or self._title,
            connection=self.connection_page.connection_profile(),
            start_node_id=self.browser_page.start_node(),
            active_page=self.current_page_id(),
            export=self.export_page.export_state(),
            monitor=self.monitor_page.monitor_state(),
            tests=self.tests_page.tests_state(),
            sequence=self.sequences_page.sequence_state(),
        )

    def apply_project_state(self, session: ProjectSession) -> None:
        """Restore a project session. Nothing connects, subscribes, downloads or runs."""
        self.connection_page.apply_profile(session.connection)
        self.browser_page.apply_start_node(session.start_node_id)
        self.export_page.apply_export_state(session.export)
        self.monitor_page.apply_monitor_state(session.monitor)
        self.tests_page.apply_tests_state(session.tests)
        self.sequences_page.apply_sequence_state(session.sequence)
        if not self.show_page(session.active_page):
            self.show_page("connection")

    def _report(self, text: Any) -> None:
        """Prefix operator-facing summaries with the session name."""
        self.report.emit(f"[{self._title}] {text}")

    def clear_focus_memory(self) -> None:
        """Forget every remembered focus (the session is going away)."""
        self._focus.clear()

    @property
    def _session_pages(self) -> tuple[Any, ...]:
        """Every page that follows the connection state, in page order."""
        return (
            self.server_page,
            self.browser_page,
            self.monitor_page,
            self.events_page,
            self.history_page,
            self.write_page,
            self.tests_page,
            self.sequences_page,
            self.export_page,
        )

    # -- connection state --------------------------------------------------
    def _on_connected(self, info: ConnectionInfo) -> None:
        self._connection = info
        self._note_connection(
            "connected",
            previous="disconnected",
            detail=f"{info.endpoint_url} {info.security_policy_label}/{info.security_mode}",
        )
        for page in self._session_pages:
            page.set_connected(True, info)
        self.export_page.refresh_namespaces()
        server = info.server_application_name or "server"
        self._set_state("connected", f"Connected · {info.security_policy_label} / {info.security_mode}", info.endpoint_url)
        self._set_title(server)
        self.message.emit(
            f"{server}: session established ({info.auth_mode}, {len(info.namespaces)} namespace(s)).",
            8000,
        )
        self._report(
            f"Connected to {info.endpoint_url} using {info.security_policy_label}/{info.security_mode} "
            f"({info.auth_mode})."
        )
        # After connecting, the operator usually wants to browse.
        self.show_page("browser")

    def _on_disconnected(self) -> None:
        self._connection = None
        self._note_connection("disconnected", previous="connected", detail="session closed")
        for page in self._session_pages:
            page.set_connected(False)
        self._set_state("disconnected", "Disconnected", "")
        self.message.emit(f"{self._title}: session closed.", 5000)
        self._report("Session closed.")

    # -- lifecycle ---------------------------------------------------------
    def shutdown(self) -> None:
        """Stop UI work for this session (the service is released by the shell).

        The recording is only *asked* to stop here — a non-blocking request; the
        shell's shutdown path flushes and closes every recorder before the
        worker loop stops, so the final batch is committed off the GUI thread.
        """
        self.connection_page.shutdown()
        for page in self._session_pages:
            page.shutdown()
        # The recording page follows the store, not the link, so it is not in
        # ``_session_pages``; its refresh timer still has to stop here.
        self.recording_page.shutdown()
        if self._recording is not None:
            self._recording.request_stop()
