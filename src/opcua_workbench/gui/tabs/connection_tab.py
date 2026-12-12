"""The Connection page: endpoint URL, security selection, discovery, connect/disconnect.

Honesty rules this page must keep:

* The advertised-endpoint table shows only the answer of the last
  **Discover endpoints** press — never a guess from the URL.
* Connecting uses exactly the selected policy/mode; the service raises instead
  of downgrading, and the refusal is shown, not swallowed.
* Passwords live only in this widget's memory for the duration of one connect;
  they are never written to a profile, a project or a log.
* The **recent-endpoint picker** only fills the URL field. Selecting an entry
  never discovers, connects or sends anything.
* A dropped link is reported as it is observed: with the reconnect supervisor
  running the chip says *reconnecting* and never claims a session that is
  still being retried; without it the loss is final until the operator
  connects again.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...config import ConnectionProfile, ConnectionSettings
from ...models import ConnectionInfo, DiscoveryResult
from ..async_runner import AsyncRunner
from ..models_table import ModelTable
from ..theme import set_chip_state
from .base import WorkbenchPage

_logger = logging.getLogger(__name__)

#: How often the page asks the service for the connection state while connected.
#: The reconnect supervisor in the client owns the retry loop; this only observes it.
STATE_POLL_INTERVAL_MS = 3_000


class ConnectionPage(WorkbenchPage):
    """Connect/disconnect one session plus the advertised-endpoint table."""

    #: Emitted after a successful connect so the window can enable the other pages.
    connected = Signal(object)
    #: Emitted after a disconnect (including a failed connect's cleanup).
    disconnected = Signal()
    #: Emitted once when the session is lost without the operator pressing Disconnect.
    connection_lost = Signal()
    #: Emitted when the client starts retrying a dropped link in the background.
    reconnect_started = Signal()
    #: Emitted when those retries restored the session.
    connection_restored = Signal()

    def __init__(self, runner: AsyncRunner, service, settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runner = runner
        self._service = service
        self._settings = settings
        self._connecting = False
        #: The settings the in-flight connect was built from; decides how a loss is
        #: handled, so toggling the checkbox mid-connect cannot change it.
        self._pending: ConnectionSettings | None = None
        #: True while the connected client has the reconnect supervisor enabled.
        self._auto_reconnect_active = False
        self._reconnecting = False
        self._link_lost_reported = False
        #: True while an error is on screen; the idle repaint must not erase it.
        self._error_shown = False
        self._connected_info: ConnectionInfo | None = None
        self._build_ui()
        self._apply_idle_ui()
        self._load_settings()

        self._state_timer = QTimer(self)
        self._state_timer.setInterval(STATE_POLL_INTERVAL_MS)
        self._state_timer.timeout.connect(self._poll_state)

    # -- UI ----------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        header = QHBoxLayout()
        title = QLabel("Connection")
        title.setObjectName("sectionTitle")
        header.addWidget(title)
        header.addStretch(1)
        self.chip = QLabel("Disconnected")
        self.chip.setObjectName("chip")
        self.chip.setAccessibleName("Connection state")
        header.addWidget(self.chip)
        layout.addLayout(header)

        note = QLabel(
            "Connect to one OPC UA server. The endpoint list below is the answer of the last "
            "“Discover endpoints” press, never a guess."
        )
        note.setObjectName("subTitle")
        note.setWordWrap(True)
        layout.addWidget(note)

        target = QGroupBox("Server")
        form = QFormLayout(target)
        self.url_edit = QLineEdit(self._settings.last_endpoint)
        self.url_edit.setPlaceholderText("opc.tcp://192.168.0.10:4840")
        self.url_edit.returnPressed.connect(self._on_discover)
        # The endpoints this profile connected to successfully before. Picking one
        # only fills the field — it never discovers or connects by itself.
        self.recent_combo = QComboBox()
        self.recent_combo.setMinimumWidth(200)
        self.recent_combo.setToolTip(
            "Endpoints connected to successfully in this profile. Selecting one fills the URL field; "
            "nothing is discovered or sent until you press Discover endpoints or Connect."
        )
        self.recent_combo.activated.connect(self._on_recent_activated)
        self._refresh_recent()
        url_row = QHBoxLayout()
        url_row.addWidget(self.url_edit, 1)
        url_row.addWidget(QLabel("Recent:"))
        url_row.addWidget(self.recent_combo)
        form.addRow("Endpoint URL", url_row)

        self.policy_combo = QComboBox()
        from ...opcua.security import all_policies

        for policy in all_policies():
            self.policy_combo.addItem(policy.label, policy.uri)
            index = self.policy_combo.count() - 1
            if policy.note:
                self.policy_combo.setItemData(index, policy.note, Qt.ToolTipRole)
        form.addRow("Security policy", self.policy_combo)

        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["None", "Sign", "SignAndEncrypt"])
        self.mode_combo.setCurrentText("None")
        form.addRow("Message security mode", self.mode_combo)

        self.auth_combo = QComboBox()
        self.auth_combo.addItems(["anonymous", "username"])
        form.addRow("Identity", self.auth_combo)

        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("user")
        self.username_edit.setEnabled(False)
        form.addRow("User", self.username_edit)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.setPlaceholderText("entered here only, never stored")
        self.password_edit.setEnabled(False)
        form.addRow("Password", self.password_edit)

        self.auth_combo.currentTextChanged.connect(self._on_auth_changed)
        layout.addWidget(target)

        resilience = QGroupBox("Resilience")
        resilience_layout = QVBoxLayout(resilience)
        self.auto_reconnect_check = QCheckBox("Keep reconnecting when the link drops")
        self.auto_reconnect_check.setToolTip(
            "Ask the client to keep retrying a dropped link with a backoff instead of releasing the "
            "session. The setting used for a connect decides how that connection's losses are handled; "
            "toggling this box only affects the next connect. Press Disconnect to stop retrying."
        )
        self.auto_reconnect_check.toggled.connect(self._on_auto_reconnect_toggled)
        resilience_layout.addWidget(self.auto_reconnect_check)
        reconnect_hint = QLabel(
            "A reconnect restores the session; it does not re-run anything that was in flight, and a "
            "write that was sent while the link dropped is reported as an unknown outcome, never retried."
        )
        reconnect_hint.setObjectName("hintLabel")
        reconnect_hint.setWordWrap(True)
        resilience_layout.addWidget(reconnect_hint)
        layout.addWidget(resilience)

        actions = QHBoxLayout()
        self.discover_btn = QPushButton("Discover endpoints")
        self.discover_btn.clicked.connect(self._on_discover)
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setObjectName("primary")
        self.connect_btn.clicked.connect(self._on_connect)
        self.disconnect_btn = QPushButton("Disconnect")
        self.disconnect_btn.setObjectName("danger")
        self.disconnect_btn.clicked.connect(self._on_disconnect)
        actions.addWidget(self.discover_btn)
        actions.addWidget(self.connect_btn)
        actions.addWidget(self.disconnect_btn)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.status_label = QLabel("Idle.")
        self.status_label.setObjectName("hintLabel")
        self.status_label.setAccessibleName("Connection status")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        #: The failure text of the last refused operation, hidden while idle. The
        #: status line stays a running commentary; this names what went wrong.
        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setAccessibleName("Connection error")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        endpoints = QGroupBox("Advertised endpoints")
        endpoint_layout = QVBoxLayout(endpoints)
        self.endpoint_table = ModelTable(["Policy", "Mode", "Tokens", "URL"])
        self.endpoint_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        endpoint_layout.addWidget(self.endpoint_table)
        layout.addWidget(endpoints, 1)

    def _on_auth_changed(self, mode: str) -> None:
        enabled = mode == "username"
        self.username_edit.setEnabled(enabled)
        self.password_edit.setEnabled(enabled)
        if not enabled:
            self.password_edit.clear()

    @property
    def status_chip(self) -> QLabel:
        """The connection chip under its window-wide name."""
        return self.chip

    # -- recent endpoints --------------------------------------------------
    def _refresh_recent(self) -> None:
        """Rebuild the recent picker from the profile. Selecting an entry fills the URL only."""
        current = self.url_edit.text().strip()
        self.recent_combo.blockSignals(True)
        self.recent_combo.clear()
        self.recent_combo.addItem("recent…" if not self._settings.recent_endpoints else "choose…", "")
        for url in self._settings.recent_endpoints:
            self.recent_combo.addItem(url, url)
        self.recent_combo.setCurrentIndex(0)
        self.recent_combo.blockSignals(False)
        self.recent_combo.setEnabled(bool(self._settings.recent_endpoints))
        if current:
            index = self.recent_combo.findText(current)
            if index >= 0:
                self.recent_combo.setCurrentIndex(index)

    def _on_recent_activated(self, index: int) -> None:
        url = self.recent_combo.itemData(index)
        if not url:
            return
        # Deliberately no discovery and no connect: the operator decides.
        self.url_edit.setText(str(url))
        self._set_status(f"URL filled from the recent list: {url}. Press Discover endpoints or Connect.")
        self.chip.setText("Endpoint selected — press Discover endpoints or Connect")

    # -- resilience --------------------------------------------------------
    def _load_settings(self) -> None:
        self.auto_reconnect_check.blockSignals(True)
        self.auto_reconnect_check.setChecked(bool(self._settings.auto_reconnect))
        self.auto_reconnect_check.blockSignals(False)

    def _on_auto_reconnect_toggled(self, checked: bool) -> None:
        self._settings.auto_reconnect = bool(checked)
        try:
            self._settings.save()
        except OSError as exc:  # pragma: no cover - depends on the profile directory
            _logger.warning("Saving the auto-reconnect preference failed: %s", exc)
        _logger.info("Automatic reconnect %s for the next connect", "enabled" if checked else "disabled")
        self._set_status(
            "Automatic reconnect will be "
            + ("requested on the next connect." if checked else "off on the next connect.")
        )

    # -- state helpers -----------------------------------------------------
    def _apply_idle_ui(self) -> None:
        busy = self._connecting
        self.discover_btn.setEnabled(not busy)
        self.connect_btn.setEnabled(not busy)
        self.disconnect_btn.setEnabled(self._service.is_connected and not busy)
        if self._reconnecting or self._error_shown:
            return  # while the supervisor retries or an error is on screen, the chip belongs to that state
        set_chip_state(self.chip, "connected" if self._service.is_connected else "")
        self.chip.setText(self._connected_chip_text() if self._service.is_connected else "Disconnected")

    def _connected_chip_text(self) -> str:
        info = self._connected_info
        if info is None:
            return "Connected"
        return f"Connected · {info.security_policy_label} / {info.security_mode}"

    def _show_error(self, message: str) -> None:
        self._error_shown = True
        set_chip_state(self.chip, "error")
        self.chip.setText("Error")
        self.error_label.setText(message)
        self.error_label.show()

    def _hide_error(self) -> None:
        self._error_shown = False
        self.error_label.clear()
        self.error_label.hide()

    def _settings_from_ui(self) -> ConnectionSettings:
        policy_uri = self.policy_combo.currentData() or "http://opcfoundation.org/UA/SecurityPolicy#None"
        auth = self.auth_combo.currentText()
        return ConnectionSettings(
            endpoint_url=self.url_edit.text().strip(),
            security_policy_uri=str(policy_uri),
            security_mode=self.mode_combo.currentText(),
            auth_mode=auth,
            username=self.username_edit.text().strip() or None if auth == "username" else None,
            password=self.password_edit.text() or None if auth == "username" else None,
            auto_reconnect=bool(self.auto_reconnect_check.isChecked()),
        )

    # -- profiles / projects -----------------------------------------------
    def connection_profile(self) -> ConnectionProfile:
        """The current editor state as a persistable profile (structurally secret-free)."""
        return self._settings_from_ui().to_profile("project")

    def apply_profile(self, profile: ConnectionProfile) -> None:
        """Fill the widgets from a saved profile or a project file. No password is ever restored."""
        self.url_edit.setText(profile.endpoint_url)
        policy_index = self.policy_combo.findData(profile.security_policy_uri)
        if policy_index >= 0:
            self.policy_combo.setCurrentIndex(policy_index)
        mode_index = self.mode_combo.findText(profile.security_mode)
        if mode_index >= 0:
            self.mode_combo.setCurrentIndex(mode_index)
        auth_index = self.auth_combo.findText(profile.auth_mode)
        if auth_index >= 0:
            self.auth_combo.setCurrentIndex(auth_index)
        self.username_edit.setText(profile.username or "")
        # Passwords are never stored in a profile or a project, so nothing restores one.
        self.password_edit.clear()
        self.auto_reconnect_check.setChecked(bool(profile.auto_reconnect))
        self._refresh_recent()
        self._set_status(f"Filled from the profile {profile.name!r}. Nothing has been sent.")

    # -- actions -----------------------------------------------------------
    def _on_discover(self) -> None:
        if self._connecting:
            return
        url = self.url_edit.text().strip()
        if not url:
            self._set_status("Enter an endpoint URL first.", error=True)
            return
        self._connecting = True
        self._apply_idle_ui()
        self._hide_error()
        self._clear_endpoints(f"Reading the advertised endpoints of {url}…")
        self._submit(
            lambda: self._service.discover(url),
            on_done=self._on_discovery,
            on_error=self._on_discovery_error,
        )

    def _clear_endpoints(self, message: str) -> None:
        self.endpoint_table.setRowCount(0)
        self._set_status(message)

    def _on_discovery(self, discovery: DiscoveryResult) -> None:
        self._connecting = False
        self.endpoint_table.row_model.set_rows(
            [
                (
                    endpoint.security_policy_label,
                    endpoint.security_mode,
                    ", ".join(endpoint.token_types),
                    endpoint.endpoint_url,
                )
                for endpoint in discovery.endpoints
            ]
        )
        name = discovery.server_application.get("application_name") or "unknown server"
        self._set_status(f"{len(discovery.endpoints)} endpoint(s) from {name}.")
        self._apply_idle_ui()

    def _on_discovery_error(self, message: str) -> None:
        self._connecting = False
        self._clear_endpoints(f"Discovery failed; no advertised endpoints are known: {message}")
        self._set_status(f"Discovery failed: {message}", error=True)
        self._show_error(f"Discovery failed: {message}")
        self._apply_idle_ui()

    def _on_connect(self) -> None:
        if self._connecting:
            return
        settings = self._settings_from_ui()
        self._pending = settings
        self._connecting = True
        self._apply_idle_ui()
        self._hide_error()
        set_chip_state(self.chip, "connecting")
        self.chip.setText("Connecting…")
        self._set_status(f"Connecting to {settings.endpoint_url}…")
        self._submit(
            lambda: self._service.connect(settings),
            on_done=self._on_connected,
            on_error=self._on_connect_error,
        )

    def _on_connected(self, info: ConnectionInfo) -> None:
        self._connecting = False
        self._connected_info = info
        self._link_lost_reported = False
        self._reconnecting = False
        # The setting used for *this* connection decides how a loss is handled;
        # toggling the checkbox afterwards only affects the next connect.
        self._auto_reconnect_active = bool(
            self._pending.auto_reconnect if self._pending is not None else self.auto_reconnect_check.isChecked()
        )
        self._settings.last_endpoint = info.endpoint_url
        self._settings.remember_endpoint(info.endpoint_url)
        self._refresh_recent()
        self._set_status(
            f"Connected to {info.server_application_name or info.endpoint_url} "
            f"({info.security_policy_label}/{info.security_mode}, {info.auth_mode})."
        )
        self._apply_idle_ui()
        self._state_timer.start()
        self.connected.emit(info)

    def _on_connect_error(self, message: str) -> None:
        self._connecting = False
        self._pending = None
        self._connected_info = None
        self._set_status(f"Connect failed: {message}", error=True)
        self._show_error(f"Connect failed: {message}")
        self._apply_idle_ui()
        self.disconnected.emit()

    def _on_disconnect(self) -> None:
        if self._connecting:
            return
        self._connecting = True
        self._state_timer.stop()
        self._apply_idle_ui()
        self._hide_error()
        self._set_status("Disconnecting…")
        self._submit(
            lambda: self._service.disconnect(),
            on_done=self._on_disconnected,
            on_error=self._on_disconnect_error,
        )

    def _on_disconnected(self, _result: object = None) -> None:
        self._connecting = False
        self._connected_info = None
        self._reconnecting = False
        self._auto_reconnect_active = False
        self._set_status("Disconnected.")
        self._apply_idle_ui()
        self.disconnected.emit()

    def _on_disconnect_error(self, message: str) -> None:
        self._connecting = False
        self._reconnecting = False
        self._auto_reconnect_active = False
        self._set_status(f"Disconnect reported: {message}", error=True)
        self._show_error(f"Disconnect reported an error: {message}")
        self._apply_idle_ui()
        self.disconnected.emit()

    # -- connection-state observation --------------------------------------
    def _poll_state(self) -> None:
        if not self._service.is_connected:
            self._state_timer.stop()
            return
        self._submit(
            lambda: self._service.connection_state(),
            on_done=self._on_state,
            on_error=lambda _message: None,
            key="connection-state",
        )

    def _on_state(self, state: Any) -> None:
        if self._closed or self._connecting:
            return
        text = str(state)
        if text == "connected":
            if self._reconnecting:
                self._reconnecting = False
                set_chip_state(self.chip, "connected")
                self.chip.setText(self._connected_chip_text())
                self._hide_error()
                self._set_status("The link was restored by the client's reconnect supervisor.")
                _logger.info("Connection restored automatically")
                self.connection_restored.emit()
            return
        # Not connected. With the supervisor running, every intermediate state means
        # "still trying" — only it decides when to give up (it never does), so the
        # chip must say *reconnecting* and never claim a session that is not there.
        if self._auto_reconnect_active:
            if not self._reconnecting:
                self._reconnecting = True
                set_chip_state(self.chip, "connecting")
                self.chip.setText("Link lost · reconnecting…")
                self.error_label.setText(
                    f"The link to the server dropped (state: {text}). The client keeps retrying with a "
                    "backoff. Press Disconnect to stop trying."
                )
                self.error_label.show()
                _logger.warning("Connection state changed to %s; retrying in the background", text)
                self.reconnect_started.emit()
            return
        # No supervisor: the loss is final until the operator connects again.
        self._state_timer.stop()
        self._reconnecting = False
        self._connected_info = None
        self._error_shown = True
        set_chip_state(self.chip, "error")
        self.chip.setText(f"Link lost ({text})")
        self.error_label.setText(
            "The connection to the server was lost. Check the server and the network, then connect again."
        )
        self.error_label.show()
        _logger.warning("Connection state changed to %s", text)
        if not self._link_lost_reported:
            self._link_lost_reported = True
            self.connection_lost.emit()

    # -- lifecycle ---------------------------------------------------------
    def set_connected(self, connected: bool, connection: ConnectionInfo | None = None) -> None:
        """Called by the window after a connect/disconnect so the chip stays honest."""
        if connection is not None:
            self._connected_info = connection
        elif not connected:
            self._connected_info = None
        self._apply_idle_ui()

    def shutdown(self) -> None:
        self._state_timer.stop()
        self._cancel_tasks()
        super().shutdown()
