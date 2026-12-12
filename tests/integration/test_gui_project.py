"""File-menu projects: save every session's state, load it back, send nothing.

A project is configuration and editor state only. These tests pin the contract
that makes that safe to hand to an operator: the document round-trips through
the window, a load replaces the sessions and restores their editors, **no**
project path connects, subscribes or sends, and a password never reaches the
file — not through the profile, not through a hand-edited document.
"""

from __future__ import annotations

import json
import time

import pytest

from opcua_workbench.config import ConnectionProfile
from opcua_workbench.project import (
    PROJECT_FORMAT,
    MonitorState,
    ProjectError,
    ProjectFile,
    ProjectSession,
)

from .gui_support import close_window, make_window

pytestmark = pytest.mark.integration


def _walk_keys(node):
    """Every dict key in a nested JSON structure, so a secret key cannot hide at depth."""
    if isinstance(node, dict):
        yield from node.keys()
        for value in node.values():
            yield from _walk_keys(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_keys(value)


def _wait(qapp, predicate, timeout: float = 20.0, message: str = "the project task") -> None:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.03)
    qapp.processEvents()
    assert predicate(), f"timed out waiting for {message}"


# ---------------------------------------------------------------------------
# Saving
# ---------------------------------------------------------------------------


def test_saving_a_project_writes_the_document_without_touching_a_server(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        page.url_edit.setText("opc.tcp://192.0.2.20:4840")
        page.auth_combo.setCurrentText("username")
        page.username_edit.setText("operator")
        page.password_edit.setText("never-stored")
        window.export_page.max_nodes_spin.setValue(4321)
        window.tests_page.root_edit.setText("i=84")

        target = tmp_path / "lab.wb-project.json"
        window.save_project(target)
        _wait(qapp, lambda: target.exists(), message="the project file to be written")

        payload = json.loads(target.read_text(encoding="utf-8"))
        assert payload["format"] == PROJECT_FORMAT
        assert payload["version"] == 2
        assert len(payload["sessions"]) == 1
        session = payload["sessions"][0]
        assert session["connection"]["endpoint_url"] == "opc.tcp://192.0.2.20:4840"
        assert session["connection"]["username"] == "operator"
        assert session["export"]["max_nodes"] == 4321
        assert session["tests"]["root_node_id"] == "i=84"
        # The password is not in the document, at any depth. (The document's own
        # note names the word "password" to explain its absence, so the check is
        # structural: no connection dict carries a password key, and the secret
        # value never appears.)
        text = target.read_text(encoding="utf-8")
        assert "never-stored" not in text
        assert "password" not in session["connection"]
        assert all("password" not in entry for entry in _walk_keys(payload))
        # Saving is a file operation: the session is untouched.
        assert not window.service.is_connected
        assert f"Project saved to {target}." in window.status_message.text()
        assert window._settings.last_project_path == str(target)
    finally:
        close_window(window)


def test_saving_captures_every_open_session(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window.workspaces[0].connection_page.url_edit.setText("opc.tcp://192.0.2.21:4840")
        second = window.add_session()
        second.connection_page.url_edit.setText("opc.tcp://192.0.2.22:4840")

        project = window.project_state()
        assert isinstance(project, ProjectFile)
        assert [session.connection.endpoint_url for session in project.sessions] == [
            "opc.tcp://192.0.2.21:4840",
            "opc.tcp://192.0.2.22:4840",
        ]
        assert [session.name for session in project.sessions] == ["Session 1", "Session 2"]
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def test_loading_a_project_restores_editors_and_connects_nothing(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        source = ProjectFile(
            sessions=[
                ProjectSession(
                    name="Boiler",
                    connection=ConnectionProfile(
                        name="Boiler",
                        endpoint_url="opc.tcp://192.0.2.30:4840",
                        auth_mode="username",
                        username="operator",
                        auto_reconnect=False,
                    ),
                    start_node_id="ns=2;s=Plant",
                    active_page="export",
                ),
                ProjectSession(name="Pump", start_node_id="i=84"),
            ]
        )
        target = tmp_path / "plant.wb-project.json"
        source.save(target)

        window.open_project(target)
        _wait(qapp, lambda: len(window.workspaces) == 2, message="two sessions to appear")

        first, second = window.workspaces
        assert first.title == "Boiler"
        assert first.connection_page.url_edit.text() == "opc.tcp://192.0.2.30:4840"
        assert first.connection_page.auth_combo.currentText() == "username"
        assert first.connection_page.username_edit.text() == "operator"
        assert first.connection_page.password_edit.text() == ""
        assert first.connection_page.auto_reconnect_check.isChecked() is False
        assert first.browser_page.start_node() == "ns=2;s=Plant"
        assert first.current_page_id() == "export"
        assert second.title == "Pump"
        assert second.browser_page.start_node() == "i=84"

        # Loading is a display decision: no session is connected or subscribed.
        assert not any(service.is_connected for service in window.services)
        assert "Project loaded" in window.status_message.text()
        report_text = window.logs_page.report_view.toPlainText()
        assert "Nothing is connected" in report_text
    finally:
        close_window(window)


def test_a_rejected_project_names_itself_and_keeps_the_sessions(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        before = list(window.workspaces)
        broken = tmp_path / "broken.wb-project.json"
        broken.write_text('{"format": "opcua-workbench-project", "version": 2}', encoding="utf-8")

        window.open_project(broken)
        _wait(qapp, lambda: "failed" in window.status_message.text().lower(), message="the refusal")

        assert "contains no sessions" in window.status_message.text()
        assert list(window.workspaces) == before  # nothing was discarded
        assert not any(service.is_connected for service in window.services)
    finally:
        close_window(window)


def test_a_newer_project_is_refused_as_written_by_a_newer_build(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        newer = tmp_path / "newer.wb-project.json"
        newer.write_text(
            json.dumps({"format": PROJECT_FORMAT, "version": 99, "sessions": []}), encoding="utf-8"
        )
        window.open_project(newer)
        _wait(qapp, lambda: "newer" in window.status_message.text().lower(), message="the refusal")
        assert "newer" in window.status_message.text()
    finally:
        close_window(window)


def test_a_secret_in_a_project_file_is_refused_before_it_is_used(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        smuggled = tmp_path / "smuggled.wb-project.json"
        smuggled.write_text(
            json.dumps(
                {
                    "format": PROJECT_FORMAT,
                    "version": 2,
                    "sessions": [
                        {
                            "name": "Sneaky",
                            "connection": {
                                "name": "Sneaky",
                                "endpoint_url": "opc.tcp://192.0.2.40:4840",
                                "password": "hunter2",
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        window.open_project(smuggled)
        _wait(qapp, lambda: "failed" in window.status_message.text().lower(), message="the refusal")
        assert "hunter2" not in window.status_message.text()  # the value is never echoed
        assert not any(service.is_connected for service in window.services)
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# The File menu and the command registry
# ---------------------------------------------------------------------------


def test_the_file_menu_project_actions_come_from_the_registry(qapp, tmp_path, monkeypatch) -> None:
    from PySide6.QtWidgets import QFileDialog

    window = make_window(qapp, tmp_path)
    try:
        assert window.commands.get("project.open").spec.shortcut == "Ctrl+O"
        assert window.commands.get("project.save").spec.shortcut == "Ctrl+S"

        # The command handlers are the dialog openers; the dialog is the only thing
        # between a command and a file, so it is stubbed before anything triggers.
        target = tmp_path / "via-menu.wb-project.json"
        window.project_state().save(target)
        asked: list[str] = []
        monkeypatch.setattr(
            QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: asked.append("open") or (str(target), ""))
        )
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: asked.append("save") or (str(target), ""))
        )

        assert window.commands.trigger("project.open") is True
        _wait(qapp, lambda: len(window.workspaces) == 1 and window.workspaces[0].title == "Session 1")
        assert window.commands.trigger("project.save") is True
        _wait(qapp, lambda: "Project saved" in window.logs_page.report_view.toPlainText())
        assert asked == ["open", "save"]  # both went through the dialog
    finally:
        close_window(window)


def test_a_cancelled_dialog_writes_and_loads_nothing(qapp, tmp_path, monkeypatch) -> None:
    from PySide6.QtWidgets import QFileDialog

    window = make_window(qapp, tmp_path)
    try:
        before = list(window.workspaces)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: ("", "")))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
        window._on_open_project()
        window._on_save_project()
        qapp.processEvents()
        assert list(window.workspaces) == before  # a dismissed dialog changes nothing
        assert not any(service.is_connected for service in window.services)
    finally:
        close_window(window)


def test_project_state_survives_a_save_and_load_round_trip(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        page = window.connection_page
        page.url_edit.setText("opc.tcp://192.0.2.50:4840")
        page.auth_combo.setCurrentText("username")
        page.username_edit.setText("operator")
        page.auto_reconnect_check.setChecked(False)
        # The monitor list is filled through the passive project API: adding a row
        # interactively requires a live connection, and a project load must not have one.
        window.monitor_page.apply_monitor_state(MonitorState(node_ids=["ns=2;s=Plant.Level"]))
        window.export_page.include_values_check.setChecked(True)

        target = tmp_path / "round.wb-project.json"
        window.save_project(target)
        _wait(qapp, lambda: target.exists(), message="the file")

        # Wipe the editors, then read the same file back.
        window.connection_page.url_edit.setText("opc.tcp://somewhere-else:4840")
        window.export_page.include_values_check.setChecked(False)
        window.monitor_page._on_clear_items()
        assert window.monitor_page._item_node_ids() == []
        window.open_project(target)
        _wait(qapp, lambda: window.connection_page.url_edit.text() == "opc.tcp://192.0.2.50:4840")

        restored = window.workspaces[0]
        assert restored.connection_page.auth_combo.currentText() == "username"
        assert restored.connection_page.username_edit.text() == "operator"
        assert restored.connection_page.password_edit.text() == ""
        assert restored.connection_page.auto_reconnect_check.isChecked() is False
        assert restored.export_page.include_values_check.isChecked() is True
        assert "ns=2;s=Plant.Level" in restored.monitor_page._item_node_ids()
        assert not restored.service.is_connected
    except ProjectError as exc:  # pragma: no cover - a broken document is a bug
        pytest.fail(f"the round trip was refused: {exc}")
    finally:
        close_window(window)


def test_a_secure_profile_round_trips_through_the_document(qapp, tmp_path) -> None:
    # The Connection page has no certificate-path widgets, so a secure profile
    # arrives through a hand-edited or imported document, never through the
    # editor. The loader must still restore policy and mode honestly.
    profile = ConnectionProfile(
        name="Secure",
        endpoint_url="opc.tcp://192.0.2.51:4840",
        security_policy_uri="http://opcfoundation.org/UA/SecurityPolicy#Basic256Sha256",
        security_mode="SignAndEncrypt",
        client_certificate_path="/lab/client.der",
        client_private_key_path="/lab/client.pem",
        auto_reconnect=False,
    )
    ProjectFile(sessions=[ProjectSession(name="Secure", connection=profile)]).save(
        tmp_path / "secure.wb-project.json"
    )

    window = make_window(qapp, tmp_path)
    try:
        window.open_project(tmp_path / "secure.wb-project.json")
        _wait(qapp, lambda: window.connection_page.url_edit.text() == "opc.tcp://192.0.2.51:4840")
        page = window.workspaces[0].connection_page
        assert page.policy_combo.currentData().endswith("#Basic256Sha256")
        assert page.mode_combo.currentText() == "SignAndEncrypt"
        assert page.auto_reconnect_check.isChecked() is False
        assert not window.workspaces[0].service.is_connected
    finally:
        close_window(window)
