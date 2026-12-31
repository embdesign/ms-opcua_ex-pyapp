"""Sessions page: discover, connect, disconnect, and the honest state of each."""

from __future__ import annotations

import functools
import logging
from contextlib import suppress

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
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

from ... import certificates, operator_text
from ...config import NONE_POLICY_URI, AppSettings, ConnectionSettings
from ...models import ConnectionInfo, DiscoveryResult, EndpointInfo
from ...operator_text import connection_failure_text
from ..async_runner import AsyncRunner
from ..certificate_dialog import ask_certificate_approval
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from ..table_clipboard import install_table_copy

_logger = logging.getLogger(__name__)

SUMMARY = (
    "Discover the endpoint list, connect to the endpoint you selected, and see exactly which "
    "endpoint was used."
)
DETAIL = (
    "Connect uses the advertised endpoint you select from the last discovery answer, with the "
    "identity and client certificate you enter. A secure endpoint needs one explicit certificate "
    "approval before it connects, and a certificate other than the approved one is refused rather "
    "than silently accepted."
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
        tap_provider=None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._manager = manager
        self._settings = settings
        # The tap of this session's active recording, or None while nothing records:
        # connection transitions reach the recording through it, never a credential.
        self._tap_provider = tap_provider
        # A per-session editor keeps its own context; the shared page follows the
        # active session when no context is given.
        self._context: SessionContext = context or manager.active or manager.create_session()
        self._discovery: DiscoveryResult | None = None
        self._selected_endpoint: EndpointInfo | None = None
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
        self.endpoints.itemSelectionChanged.connect(self._on_endpoint_selected)

        self.selected_endpoint_label = QLabel(
            "No advertised endpoint selected: Connect uses SecurityPolicy None with anonymous "
            "identity.",
            self,
        )
        self.selected_endpoint_label.setObjectName("mutedLabel")
        self.selected_endpoint_label.setWordWrap(True)
        self.username_edit = QLineEdit(self)
        self.username_edit.setPlaceholderText("User name (empty = anonymous)")
        self.password_edit = QLineEdit(self)
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("Password (kept in memory only)")
        self.client_certificate_edit = QLineEdit(self)
        self.client_certificate_edit.setPlaceholderText("Client certificate (.der or .pem)")
        self.client_key_edit = QLineEdit(self)
        self.client_key_edit.setPlaceholderText("Client private key (.pem)")
        certificate_button = QPushButton("Choose…", self)
        certificate_button.clicked.connect(
            functools.partial(
                self._browse, self.client_certificate_edit, "Choose the client certificate"
            )
        )
        key_button = QPushButton("Choose…", self)
        key_button.clicked.connect(
            functools.partial(self._browse, self.client_key_edit, "Choose the client private key")
        )
        identity_note = QLabel(
            "The password is kept in memory only; it is never saved and never logged. A secure "
            "endpoint is asked about once per certificate: approving one stores its fingerprint in "
            "this machine's trust store.",
            self,
        )
        identity_note.setObjectName("mutedLabel")
        identity_note.setWordWrap(True)

        certificate_row = QHBoxLayout()
        certificate_row.addWidget(self.client_certificate_edit, 1)
        certificate_row.addWidget(certificate_button)
        key_row = QHBoxLayout()
        key_row.addWidget(self.client_key_edit, 1)
        key_row.addWidget(key_button)
        identity_form = QFormLayout()
        identity_form.addRow("Selected endpoint", self.selected_endpoint_label)
        identity_form.addRow("User", self.username_edit)
        identity_form.addRow("Password", self.password_edit)
        identity_form.addRow("Client certificate", certificate_row)
        identity_form.addRow("Client key", key_row)
        identity_box = QGroupBox("Security and identity", self)
        identity_layout = QVBoxLayout(identity_box)
        identity_layout.addLayout(identity_form)
        identity_layout.addWidget(identity_note)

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
        layout.addWidget(identity_box)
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

    def _browse(self, target: QLineEdit, title: str) -> None:
        """Pick one local file into a field; this reads no certificate and connects nothing."""
        path, _selected_filter = QFileDialog.getOpenFileName(self, title)
        if path:
            target.setText(path)

    def selected_endpoint(self) -> EndpointInfo | None:
        """The advertised endpoint the operator selected from the last discovery, if any."""
        return self._selected_endpoint

    def _on_endpoint_selected(self) -> None:
        if self._discovery is None:
            self._selected_endpoint = None
            return
        rows = self.endpoints.selectionModel().selectedRows()
        row = rows[0].row() if rows else -1
        if row < 0 or row >= len(self._discovery.endpoints):
            self._selected_endpoint = None
        else:
            self._selected_endpoint = self._discovery.endpoints[row]
        endpoint = self._selected_endpoint
        if endpoint is None:
            self.selected_endpoint_label.setText(
                "No advertised endpoint selected: Connect uses SecurityPolicy None with anonymous "
                "identity."
            )
            return
        if endpoint.endpoint_url:
            self.endpoint_edit.setText(endpoint.endpoint_url)
        self.selected_endpoint_label.setText(
            f"{endpoint.security_policy_label}/{endpoint.security_mode} at "
            f"{endpoint.endpoint_url} — server certificate SHA-256 "
            f"{endpoint.certificate_sha256 or 'not advertised'}"
        )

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
        self._selected_endpoint = None
        self.selected_endpoint_label.setText(
            "No advertised endpoint selected: Connect uses SecurityPolicy None with anonymous "
            "identity."
        )
        self.endpoints.blockSignals(True)
        self.endpoints.clearSelection()
        self.endpoints.setRowCount(len(result.endpoints))
        for row, endpoint in enumerate(result.endpoints):
            self.endpoints.setItem(row, 0, QTableWidgetItem(endpoint.endpoint_url))
            self.endpoints.setItem(row, 1, QTableWidgetItem(f"{endpoint.security_policy_label}/{endpoint.security_mode}"))
            self.endpoints.setItem(row, 2, QTableWidgetItem(str(endpoint.security_level)))
            self.endpoints.setItem(row, 3, QTableWidgetItem(", ".join(endpoint.user_token_types) or "anonymous"))
        self.endpoints.blockSignals(False)
        name = result.server_application.application_name or "unnamed server"
        self._set_busy(False)
        self._set_status(
            f"{len(result.endpoints)} endpoint(s) advertised by {name} at {url}. Select one to "
            "connect to it; with none selected Connect uses SecurityPolicy None and anonymous "
            "identity."
        )

    def _on_connect(self) -> None:
        url = self._url()
        if not url:
            self._set_status("Enter an endpoint URL first.")
            return
        endpoint = self._selected_endpoint
        settings = ConnectionSettings(
            endpoint_url=url,
            security_policy_uri=endpoint.security_policy_uri if endpoint else NONE_POLICY_URI,
            security_mode=endpoint.security_mode if endpoint else "None",
            auto_reconnect=self._settings.auto_reconnect,
        )
        username = self.username_edit.text().strip()
        if username:
            settings.auth_mode = "username"
            settings.username = username
            settings.password = self.password_edit.text() or None
        certificate = self.client_certificate_edit.text().strip()
        key = self.client_key_edit.text().strip()
        if certificate:
            settings.client_certificate_path = certificate
        if key:
            settings.client_private_key_path = key
        approval: tuple[str, str, str] | None = None
        if settings.is_secure:
            if endpoint is None:
                self._set_status(
                    "Select a discovered secure endpoint before connecting to it; this client "
                    "never picks a security policy on its own."
                )
                return
            der, approval = self._approved_certificate(endpoint, url)
            if der is None:
                return
            settings.server_certificate_der = der
        self._set_busy(True)
        self._set_status(f"Connecting to {url}…")
        if approval is not None:
            # Remembering an approval writes the trust store: never on the GUI thread.
            self._runner.submit_call(
                self._remember_approval,
                approval,
                on_done=functools.partial(self._connect_now, settings, url),
                on_error=functools.partial(self._on_error, f"Connection to {url}"),
            )
        else:
            self._connect_now(settings, url)

    def _connect_now(
        self, settings: ConnectionSettings, url: str, _result: object = None
    ) -> None:
        self._runner.submit(
            lambda: self._context.service.connect(settings),
            on_done=functools.partial(self._on_connected, url),
            on_error=functools.partial(self._on_error, f"Connection to {url}"),
        )

    def _remember_approval(self, record: tuple[str, str, str]) -> None:
        """Store one explicitly approved certificate (runs on the executor, not the GUI thread)."""
        digest, subject, pem = record
        self._manager.trust_store.add(digest, subject=subject, pem=pem)

    def _approved_certificate(
        self, endpoint: EndpointInfo, url: str
    ) -> tuple[bytes | None, tuple[str, str, str] | None]:
        """The DER to connect with, and an approval to remember when it is a new one.

        An advertised certificate is never accepted because it was seen: it is accepted
        because its fingerprint is already in the trust store, or because the operator
        approved this exact fingerprint in the dialog just now.
        """
        der = endpoint.certificate_der
        if not der:
            self._set_status(operator_text.certificate_not_advertised_text(url))
            return None, None
        digest = certificates.fingerprint(der)
        advertised = endpoint.certificate_sha256
        if advertised and digest != advertised:
            self._set_status(
                "Nothing was connected: the certificate this endpoint sent does not match the "
                f"fingerprint it advertised ({advertised})."
            )
            return None, None
        if self._manager.trust_store.is_trusted(digest):
            return der, None
        summary = certificates.summarise(der)
        if summary is None:
            # Nothing is trusted that could not be shown to the operator first.
            self._set_status(operator_text.certificate_unreadable_text(digest))
            return None, None
        if not ask_certificate_approval(
            self, summary, digest, endpoint.endpoint_url or url
        ):
            self._set_status("Nothing was connected: the server certificate was not approved.")
            return None, None
        return der, (digest, summary.subject, certificates.pem_text(der))

    def _on_connected(self, url: str, connection: ConnectionInfo) -> None:
        self._context.set_connection(connection)
        self._manager.activate(self._context)
        self._settings.remember_endpoint(url)
        self._settings.last_endpoint = url
        self._runner.submit_call(self._settings.save)
        self._note_transition("connected", connection.endpoint_url)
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
        connection = self._context.connection
        endpoint = connection.endpoint_url if connection is not None else self._url()
        self._note_transition("disconnected", endpoint)
        self._context.set_connection(None)
        self._set_busy(False)
        self._set_status("Disconnected. The server was not contacted again.")

    def _note_transition(self, state: str, endpoint: str = "") -> None:
        """Record a connection-state change into this session's active recording.

        The tap is looked up on every call, so a recording started later simply covers
        the transitions from then on; the endpoint is the URL the session used and
        never a credential.
        """
        provider = self._tap_provider
        if provider is None:
            return
        tap = provider()
        if tap is not None:
            tap.note_transition(state, endpoint or self._url())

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
