"""The Connection page's state surface: error label, chip, recent picker, resilience.

These pin the honesty rules of the page rather than the happy path (which
``test_gui_workflows`` covers): a refused operation names itself in
``error_label``; the recent picker only fills the URL and never sends anything;
the reconnect chip never claims a session the client is still retrying; and a
profile restore never restores a password.
"""

from __future__ import annotations

import pytest

from opcua_workbench.config import AppSettings, ConnectionProfile
from opcua_workbench.models import ConnectionInfo

from .gui_support import close_window, free_port, make_window, pump

pytestmark = pytest.mark.integration


def _info(label: str = "None", mode: str = "None") -> ConnectionInfo:
    return ConnectionInfo(
        endpoint_url="opc.tcp://127.0.0.1:4840",
        security_policy_uri=f"http://opcfoundation.org/UA/SecurityPolicy#{label}",
        security_policy_label=label,
        security_mode=mode,
        auth_mode="anonymous",
    )


# ---------------------------------------------------------------------------
# The error label
# ---------------------------------------------------------------------------


def test_the_error_label_is_hidden_while_idle(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        assert page.error_label.text() == ""
        assert page.error_label.isHidden()
        # The chip is reachable under its window-wide name too.
        assert page.status_chip is page.chip
        assert page.status_chip.text() == "Disconnected"
    finally:
        close_window(window)


def test_a_refused_connect_names_itself_in_the_error_label(qapp, tmp_path) -> None:
    port = free_port()  # bound and released: connecting is refused quickly
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        page.url_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        page._on_connect()
        pump(qapp, lambda: not page.error_label.isHidden(), timeout=45, message="the connect to fail")
        assert "Connect failed" in page.error_label.text()
        assert page.status_chip.text() == "Error"
        assert "Connect failed" in page.status_label.text()
        assert not window.service.is_connected
        # A later successful-looking state clears it again.
        page._hide_error()
        assert page.error_label.isHidden()
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# The recent-endpoint picker
# ---------------------------------------------------------------------------


def test_the_recent_picker_only_fills_the_url_and_never_sends(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        settings = window._settings
        settings.recent_endpoints = ["opc.tcp://192.0.2.10:4840", "opc.tcp://192.0.2.11:4840"]
        page._refresh_recent()
        assert page.recent_combo.isEnabled()
        # Index 0 is the placeholder; the entries carry their URL as data.
        assert page.recent_combo.itemData(0) == ""
        assert page.recent_combo.itemData(2) == "opc.tcp://192.0.2.11:4840"

        page.url_edit.clear()
        page.recent_combo.activated.emit(2)
        pump(qapp, lambda: page.url_edit.text() == "opc.tcp://192.0.2.11:4840")
        # Selecting an entry performs no device activity at all.
        assert not window.service.is_connected
        assert window.service.discovery is None
        assert "recent list" in page.status_label.text()
        assert "Discover endpoints or Connect" in page.status_chip.text()

        # An empty profile leaves the picker disabled rather than offering nothing.
        settings.recent_endpoints = []
        page._refresh_recent()
        assert not page.recent_combo.isEnabled()
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Resilience
# ---------------------------------------------------------------------------


def test_the_auto_reconnect_box_reflects_and_persists_the_setting(qapp, tmp_path, monkeypatch) -> None:
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        saved: list[bool] = []
        monkeypatch.setattr(AppSettings, "save", lambda self, path=None: saved.append(True))

        assert page.auto_reconnect_check.isChecked() == bool(window._settings.auto_reconnect)
        # Drive from a known state: an ambient (shared) settings.json could
        # already hold either value, and Qt only emits ``toggled`` — and so only
        # saves — on a real change. Start from "on" so the toggle below is real.
        page.auto_reconnect_check.setChecked(True)
        saved.clear()
        page.auto_reconnect_check.setChecked(False)
        assert window._settings.auto_reconnect is False
        assert saved == [True]
        assert "off on the next connect" in page.status_label.text()

        # The setting used for a connect decides how that connection's loss is
        # handled, so the box is only read when the request is built.
        page.auto_reconnect_check.setChecked(True)
        settings = page._settings_from_ui()
        assert settings.auto_reconnect is True
    finally:
        close_window(window)


def test_a_dropped_link_with_the_supervisor_says_reconnecting(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        page._connected_info = _info()
        page._auto_reconnect_active = True
        started: list[bool] = []
        restored: list[bool] = []
        lost: list[bool] = []
        page.reconnect_started.connect(lambda: started.append(True))
        page.connection_restored.connect(lambda: restored.append(True))
        page.connection_lost.connect(lambda: lost.append(True))

        page._on_state("disconnected")
        assert started == [True]
        assert lost == []  # a retry in progress is never reported as a loss
        assert page.status_chip.text() == "Link lost · reconnecting…"
        assert "keeps retrying" in page.error_label.text()
        assert not page.error_label.isHidden()
        # The chip stays honest while idle too: it must not snap back to Connected.
        page._apply_idle_ui()
        assert page.status_chip.text() == "Link lost · reconnecting…"

        # A repeat of the same state does not emit the signal twice.
        page._on_state("disconnected")
        assert started == [True]

        page._on_state("connected")
        assert restored == [True]
        assert page.status_chip.text().startswith("Connected")
        assert page.error_label.isHidden()
    finally:
        close_window(window)


def test_a_dropped_link_without_the_supervisor_is_final(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        page._connected_info = _info()
        page._auto_reconnect_active = False
        started: list[bool] = []
        lost: list[bool] = []
        page.reconnect_started.connect(lambda: started.append(True))
        page.connection_lost.connect(lambda: lost.append(True))

        page._on_state("disconnected")
        assert started == []
        assert lost == [True]
        assert page.status_chip.text().startswith("Link lost")
        assert "connect again" in page.error_label.text()
        # The loss is reported once, not on every poll.
        page._on_state("disconnected")
        assert lost == [True]
    finally:
        close_window(window)


def test_the_setting_used_for_the_connect_decides_the_loss(qapp, tmp_path) -> None:
    """Toggling the box after a connect cannot change how that link's loss reads."""
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        page._connected_info = _info()
        # This connection was asked to retry; the box now says otherwise.
        page._pending = page._settings_from_ui()
        page._pending.auto_reconnect = False
        page.auto_reconnect_check.setChecked(True)
        page._on_connected(_info())
        assert page._auto_reconnect_active is False

        lost: list[bool] = []
        page.connection_lost.connect(lambda: lost.append(True))
        page._on_state("disconnected")
        assert lost == [True]
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Profiles (the project page's building block)
# ---------------------------------------------------------------------------


def test_a_profile_round_trips_without_a_password(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        page.url_edit.setText("opc.tcp://192.0.2.5:4840")
        page.mode_combo.setCurrentText("None")
        page.auth_combo.setCurrentText("username")
        page.username_edit.setText("operator")
        page.password_edit.setText("hunter2")
        page.auto_reconnect_check.setChecked(False)

        profile = page.connection_profile()
        assert isinstance(profile, ConnectionProfile)
        assert profile.endpoint_url == "opc.tcp://192.0.2.5:4840"
        assert profile.auth_mode == "username"
        assert profile.username == "operator"
        assert profile.auto_reconnect is False
        # Structurally secret-free: the profile has no password field at all.
        assert not hasattr(profile, "password")
        assert "hunter2" not in repr(profile)
        assert "hunter2" not in str(profile.to_dict())

        # Restoring fills the widgets and never invents a password.
        page.password_edit.setText("something else")
        page.apply_profile(profile)
        assert page.url_edit.text() == "opc.tcp://192.0.2.5:4840"
        assert page.username_edit.text() == "operator"
        assert page.password_edit.text() == ""
        assert page.auto_reconnect_check.isChecked() is False
        assert not window.service.is_connected
        assert "Nothing has been sent" in page.status_label.text()
    finally:
        close_window(window)
