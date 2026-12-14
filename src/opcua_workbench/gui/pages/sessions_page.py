"""Sessions page: discover, connect, disconnect, and the honest state of each."""

from __future__ import annotations

import functools
import logging
from contextlib import suppress

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...config import AppSettings, ConnectionSettings
from ...models import ConnectionInfo, DiscoveryResult
from ...operator_text import connection_failure_text
from ..async_runner import AsyncRunner
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from ..table_clipboard import install_table_copy

_logger = logging.getLogger(__name__)

SUMMARY = "Discover the endpoint list, connect anonymously, and see exactly which endpoint was used."
DETAIL = (
    "Connect uses the endpoint you select from the last discovery answer. This build offers "
    "SecurityPolicy None with anonymous identity; a secure endpoint is refused rather than "
    "silently downgraded."
)


class SessionsPage(QWidget):
    """Connection form and the session facts."""

    session_ready = Signal(object)  # SessionContext
    server_status_requested = Signal()
    events_requested = Signal()
    recording_requested = Signal()
    checks_requested = Signal()
    status_changed = Signal(str)

    def __init__(
        self,
        runner: AsyncRunner,
        manager: SessionManager,
        settings: AppSettings,
        parent: QWidget | None = None,
        *,
        context: SessionContext | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._manager = manager
        self._settings = settings
        # A per-session editor keeps its own context; the shared page follows the
        # active session when no context is given.
        self._context: SessionContext = context or manager.active or manager.create_session()
        self._discovery: DiscoveryResult | None = None
        self._busy = False

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.endpoint_edit = QLineEdit(settings.last_endpoint, self)
        self.endpoint_edit.setPlaceholderText("opc.tcp://127.0.0.1:4840")
        self.recent_combo = QComboBox(self)
        self.recent_combo.addItem("Recent endpoints…")
        for url in settings.recent_endpoints:
            self.recent_combo.addItem(url)
        self.recent_combo.activated.connect(self._on_recent_selected)

        self.discover_button = QPushButton("Discover endpoints", self)
        self.discover_button.clicked.connect(self._on_discover)
        self.connect_button = QPushButton("Connect", self)
        self.connect_button.clicked.connect(self._on_connect)
        self.disconnect_button = QPushButton("Disconnect", self)
        self.disconnect_button.clicked.connect(self._on_disconnect)
        self.disconnect_button.setEnabled(False)
        self.server_status_button = QPushButton("Server status…", self)
        self.server_status_button.clicked.connect(self._on_server_status_clicked)
        self.server_status_button.setEnabled(False)
        self.events_button = QPushButton("Events…", self)
        self.events_button.clicked.connect(self._on_events_clicked)
        self.events_button.setEnabled(False)
        self.recording_button = QPushButton("Recording…", self)
        self.recording_button.clicked.connect(self._on_recording_clicked)
        self.recording_button.setEnabled(True)
        self.checks_button = QPushButton("Checks…", self)
        self.checks_button.clicked.connect(self._on_checks_clicked)
        self.checks_button.setEnabled(False)

        buttons = QHBoxLayout()
        buttons.addWidget(self.discover_button)
        buttons.addWidget(self.connect_button)
        buttons.addWidget(self.disconnect_button)
        buttons.addWidget(self.server_status_button)
        buttons.addWidget(self.events_button)
        buttons.addWidget(self.recording_button)
        buttons.addWidget(self.checks_button)
        buttons.addStretch(1)

        form = QFormLayout()
        form.addRow("Endpoint", self.endpoint_edit)
        form.addRow("", self.recent_combo)

        connection_box = QGroupBox("Connection", self)
        connection_layout = QVBoxLayout(connection_box)
        connection_layout.addLayout(form)
        connection_layout.addLayout(buttons)

        self.endpoints = QTableWidget(0, 4, self)
        self.endpoints.setHorizontalHeaderLabels(["Advertised endpoint", "Security", "Level", "Identity"])
        self.endpoints.verticalHeader().setVisible(False)
        self.endpoints.setAlternatingRowColors(True)
        self.endpoints.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.endpoints.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        install_table_copy(self.endpoints)

        self.status_label = QLabel("Not connected.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)
        self.info_label = QLabel("", self)
        self.info_label.setObjectName("mutedLabel")
        self.info_label.setWordWrap(True)
        self.info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addWidget(connection_box)
        layout.addWidget(QLabel("Endpoints advertised by the last discovery", self))
        layout.addWidget(self.endpoints, 1)
        layout.addWidget(self.status_label)
        layout.addWidget(self.info_label)

        self._context.connection_changed.connect(self._on_connection_changed)
        self._refresh()

    # -- facts ------------------------------------------------------------
    @property
    def session_context(self) -> SessionContext:
        return self._context

    def set_context(self, context: SessionContext | None) -> None:
        """Follow the window's active session; switching never connects or sends."""
        if context is None or context is self._context:
            return
        with suppress(RuntimeError, TypeError):
            self._context.connection_changed.disconnect(self._on_connection_changed)
        self._context = context
        context.connection_changed.connect(self._on_connection_changed)
        self._refresh()
        self._set_status(f"Active session {context.session_id}. Nothing was connected by the switch.")

    def _url(self) -> str:
        return self.endpoint_edit.text().strip()

    def current_endpoint(self) -> str:
        return self._url()

    def set_endpoint(self, url: str) -> None:
        """Fill the field only: a project load never discovers, connects or sends."""
        self.endpoint_edit.setText(str(url or ""))

    # -- actions ----------------------------------------------------------
    def _on_recent_selected(self, index: int) -> None:
        url = self.recent_combo.itemText(index)
        if index > 0 and url:
            self.endpoint_edit.setText(url)
            self.status_label.setText(f"Endpoint field filled from the recent list: {url}. Nothing was sent.")

    def _on_discover(self) -> None:
        url = self._url()
        if not url:
            self._set_status("Enter an endpoint URL first.")
            return
        self._set_busy(True)
        self._set_status(f"Discovering the advertised endpoints of {url}…")
        self._runner.submit(
            lambda: self._context.service.discover(url),
            on_done=functools.partial(self._on_discovered, url),
            on_error=functools.partial(self._on_error, f"Discovery of {url}"),
        )

    def _on_discovered(self, url: str, result: DiscoveryResult) -> None:
        self._discovery = result
        self.endpoints.setRowCount(len(result.endpoints))
        for row, endpoint in enumerate(result.endpoints):
            self.endpoints.setItem(row, 0, QTableWidgetItem(endpoint.endpoint_url))
            self.endpoints.setItem(row, 1, QTableWidgetItem(f"{endpoint.security_policy_label}/{endpoint.security_mode}"))
            self.endpoints.setItem(row, 2, QTableWidgetItem(str(endpoint.security_level)))
            self.endpoints.setItem(row, 3, QTableWidgetItem(", ".join(endpoint.user_token_types) or "anonymous"))
        name = result.server_application.application_name or "unnamed server"
        self._set_busy(False)
        self._set_status(
            f"{len(result.endpoints)} endpoint(s) advertised by {name} at {url}. "
            "Connect uses SecurityPolicy None with anonymous identity."
        )

    def _on_connect(self) -> None:
        url = self._url()
        if not url:
            self._set_status("Enter an endpoint URL first.")
            return
        settings = ConnectionSettings(endpoint_url=url, auto_reconnect=self._settings.auto_reconnect)
        self._set_busy(True)
        self._set_status(f"Connecting to {url}…")
        self._runner.submit(
            lambda: self._context.service.connect(settings),
            on_done=functools.partial(self._on_connected, url),
            on_error=functools.partial(self._on_error, f"Connection to {url}"),
        )

    def _on_connected(self, url: str, connection: ConnectionInfo) -> None:
        self._context.set_connection(connection)
        self._manager.activate(self._context)
        self._settings.remember_endpoint(url)
        self._settings.last_endpoint = url
        self._runner.submit_call(self._settings.save)
        self._set_busy(False)
        self._set_status(f"Connected: {connection.headline()}")
        self.session_ready.emit(self._context)

    def _on_disconnect(self) -> None:
        self._set_busy(True)
        self._set_status("Disconnecting…")
        self._runner.submit(
            self._context.service.disconnect,
            on_done=functools.partial(self._on_disconnected),
            on_error=functools.partial(self._on_error, "Disconnect"),
        )

    def _on_server_status_clicked(self) -> None:
        if not self._context.is_connected:
            self._set_status("Connect a session before reading the server status.")
            return
        self.server_status_requested.emit()

    def _on_recording_clicked(self) -> None:
        """Recording needs no connection: it stores what this session observes."""
        self.recording_requested.emit()

    def _on_events_clicked(self) -> None:
        if not self._context.is_connected:
            self._set_status("Connect a session before subscribing to events.")
            return
        self.events_requested.emit()

    def _on_checks_clicked(self) -> None:
        if not self._context.is_connected:
            self._set_status("Connect a session before running the checks.")
            return
        self.checks_requested.emit()

    def _on_disconnected(self, _result: object = None) -> None:
        self._context.set_connection(None)
        self._set_busy(False)
        self._set_status("Disconnected. The server was not contacted again.")

    def _on_error(self, action: str, message: str) -> None:
        self._set_busy(False)
        self._set_status(connection_failure_text(self._url(), message) if "Discovery" in action else message)

    # -- state ------------------------------------------------------------
    def _on_connection_changed(self, connection: ConnectionInfo | None) -> None:
        self._refresh()

    def _refresh(self) -> None:
        connected = self._context.is_connected
        self.disconnect_button.setEnabled(connected and not self._busy)
        self.server_status_button.setEnabled(connected and not self._busy)
        self.events_button.setEnabled(connected and not self._busy)
        self.checks_button.setEnabled(connected and not self._busy)
        self.info_label.setText(self._context.label() if connected else "")
        if not connected and not self._busy:
            self.connect_button.setEnabled(True)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.discover_button.setEnabled(not busy)
        self.connect_button.setEnabled(not busy)
        self.disconnect_button.setEnabled(not busy and self._context.is_connected)
        self.server_status_button.setEnabled(not busy and self._context.is_connected)
        self.events_button.setEnabled(not busy and self._context.is_connected)
        self.checks_button.setEnabled(not busy and self._context.is_connected)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        """No owned resources; the manager releases the session."""


__all__ = ["SessionsPage"]
