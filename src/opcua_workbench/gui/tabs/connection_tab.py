"""The Connection page: endpoint URL, security selection, discovery, connect/disconnect.

Honesty rules this page must keep:

* The advertised-endpoint table shows only the answer of the last
  **Discover endpoints** press — never a guess from the URL.
* Connecting uses exactly the selected policy/mode; the service raises instead
  of downgrading, and the refusal is shown, not swallowed.
* Passwords live only in this widget's memory for the duration of one connect;
  they are never written to a profile, a project or a log.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...config import ConnectionSettings
from ...models import ConnectionInfo, DiscoveryResult
from ..async_runner import AsyncRunner
from ..theme import set_chip_state
from .base import WorkbenchPage

_logger = logging.getLogger(__name__)


class ConnectionPage(WorkbenchPage):
    """Connect/disconnect one session plus the advertised-endpoint table."""

    #: Emitted after a successful connect so the window can enable the other pages.
    connected = Signal(object)
    #: Emitted after a disconnect (including a failed connect's cleanup).
    disconnected = Signal()

    def __init__(self, runner: AsyncRunner, service, settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runner = runner
        self._service = service
        self._settings = settings
        self._connecting = False
        self._build_ui()
        self._apply_idle_ui()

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
        form.addRow("Endpoint URL", self.url_edit)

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
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        endpoints = QGroupBox("Advertised endpoints")
        endpoint_layout = QVBoxLayout(endpoints)
        self.endpoint_table = QTableWidget(0, 4)
        self.endpoint_table.setHorizontalHeaderLabels(["Policy", "Mode", "Tokens", "URL"])
        self.endpoint_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.endpoint_table.verticalHeader().setVisible(False)
        self.endpoint_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.endpoint_table.setSelectionBehavior(QTableWidget.SelectRows)
        endpoint_layout.addWidget(self.endpoint_table)
        layout.addWidget(endpoints, 1)

    def _on_auth_changed(self, mode: str) -> None:
        enabled = mode == "username"
        self.username_edit.setEnabled(enabled)
        self.password_edit.setEnabled(enabled)
        if not enabled:
            self.password_edit.clear()

    # -- state helpers -----------------------------------------------------
    def _apply_idle_ui(self) -> None:
        busy = self._connecting
        self.discover_btn.setEnabled(not busy)
        self.connect_btn.setEnabled(not busy)
        self.disconnect_btn.setEnabled(self._service.is_connected and not busy)
        set_chip_state(self.chip, "connected" if self._service.is_connected else "")
        self.chip.setText("Connected" if self._service.is_connected else "Disconnected")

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
        )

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
        self.endpoint_table.setRowCount(len(discovery.endpoints))
        for row, endpoint in enumerate(discovery.endpoints):
            values = (
                endpoint.security_policy_label,
                endpoint.security_mode,
                ", ".join(endpoint.token_types),
                endpoint.endpoint_url,
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.endpoint_table.setItem(row, column, item)
        name = discovery.server_application.get("application_name") or "unknown server"
        self._set_status(f"{len(discovery.endpoints)} endpoint(s) from {name}.")
        self._apply_idle_ui()

    def _on_discovery_error(self, message: str) -> None:
        self._connecting = False
        self._clear_endpoints(f"Discovery failed; no advertised endpoints are known: {message}")
        self._set_status(f"Discovery failed: {message}", error=True)
        self._apply_idle_ui()

    def _on_connect(self) -> None:
        if self._connecting:
            return
        settings = self._settings_from_ui()
        self._connecting = True
        self._apply_idle_ui()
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
        self._settings.last_endpoint = info.endpoint_url
        self._settings.remember_endpoint(info.endpoint_url)
        self._set_status(
            f"Connected to {info.server_application_name or info.endpoint_url} "
            f"({info.security_policy_label}/{info.security_mode}, {info.auth_mode})."
        )
        self._apply_idle_ui()
        self.connected.emit(info)

    def _on_connect_error(self, message: str) -> None:
        self._connecting = False
        self._set_status(f"Connect failed: {message}", error=True)
        self._apply_idle_ui()
        self.disconnected.emit()

    def _on_disconnect(self) -> None:
        if self._connecting:
            return
        self._connecting = True
        self._apply_idle_ui()
        self._set_status("Disconnecting…")
        self._submit(
            lambda: self._service.disconnect(),
            on_done=self._on_disconnected,
            on_error=self._on_disconnect_error,
        )

    def _on_disconnected(self, _result: object = None) -> None:
        self._connecting = False
        self._set_status("Disconnected.")
        self._apply_idle_ui()
        self.disconnected.emit()

    def _on_disconnect_error(self, message: str) -> None:
        self._connecting = False
        self._set_status(f"Disconnect reported: {message}", error=True)
        self._apply_idle_ui()
        self.disconnected.emit()

    # -- lifecycle ---------------------------------------------------------
    def set_connected(self, connected: bool, connection: ConnectionInfo | None = None) -> None:
        """Called by the window after a connect/disconnect so the chip stays honest."""
        self._apply_idle_ui()

    def shutdown(self) -> None:
        self._cancel_tasks()
        super().shutdown()
