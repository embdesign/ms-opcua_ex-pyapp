"""Headless tests for named window layouts and the dock registry.

These pin the two contracts the layout feature must keep:

* a saved arrangement survives a second window (capture, persist, re-apply),
  and a corrupt or newer layouts file recovers to the default with the operator
  told — never a silent reset;
* applying a layout or hiding a panel is a **display decision only**: it never
  connects, disconnects, subscribes or otherwise touches a session.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.dock_registry import DockRegistry
from opcua_workbench.gui.main_window import MainWindow
from opcua_workbench.layouts import LayoutStore, NamedLayout, PanelState
from opcua_workbench.session import open_session_context

from .gui_support import close_window, connect_window, free_port, start_demo_server, stop_demo_server


def _make_window(qapp, tmp_path: Path, settings_path: Path, layouts_path: Path) -> MainWindow:
    """A window over an isolated settings file and layouts file (never the real profile)."""
    runner = AsyncRunner()
    runner.start()
    trust_store = TrustStore(tmp_path / "trust.json")
    context = open_session_context(trust_store)
    settings = AppSettings.load(settings_path)
    window = MainWindow(
        runner,
        context.service,
        settings,
        trust_store=trust_store,
        layout_store=LayoutStore(layouts_path),
    )
    window._wb_runner = runner  # owned by the test for teardown
    window._wb_context = context
    return window


# ---------------------------------------------------------------------------
# Registry capture / apply
# ---------------------------------------------------------------------------


def test_the_registry_registers_the_two_shipped_panels(qapp, tmp_path) -> None:
    window = _make_window(qapp, tmp_path, tmp_path / "settings.json", tmp_path / "layouts.json")
    try:
        assert window.dock_registry.panel_ids() == {"inspector", "log"}
        assert window.dock_registry.dock("inspector") is window.inspector_dock
        assert window.dock_registry.dock("log") is window.log_dock
    finally:
        close_window(window)


def test_a_dock_id_is_registered_once(qapp, tmp_path) -> None:
    window = _make_window(qapp, tmp_path, tmp_path / "settings.json", tmp_path / "layouts.json")
    try:
        registry = DockRegistry(window)
        registry.register("inspector", "Inspector", window.inspector_dock)
        try:
            registry.register("inspector", "Again", window.log_dock)
        except ValueError as exc:
            assert "already registered" in str(exc)
        else:  # pragma: no cover - the duplicate must raise
            raise AssertionError("a duplicate dock id was accepted")
        registry.unregister("inspector")
        assert registry.panel_ids() == set()
    finally:
        close_window(window)


def test_capturing_a_layout_records_both_docks_and_a_state_blob(qapp, tmp_path) -> None:
    window = _make_window(qapp, tmp_path, tmp_path / "settings.json", tmp_path / "layouts.json")
    try:
        layout = window.dock_registry.capture("Mine")
        assert layout.name == "Mine"
        assert {panel.panel_id for panel in layout.panels} == {"inspector", "log"}
        # The state blob is opaque base64 the registry produced from Qt.
        assert base64.b64decode(layout.state, validate=True)
    finally:
        close_window(window)


def test_hiding_a_panel_through_the_registry_changes_only_visibility(qapp, tmp_path) -> None:
    window = _make_window(qapp, tmp_path, tmp_path / "settings.json", tmp_path / "layouts.json")
    try:
        window.show()
        qapp.processEvents()
        window.dock_registry.set_visible("log", False)
        assert window.dock_registry.is_visible("log") is False
        assert window.log_dock.isVisible() is False
        window.dock_registry.set_visible("log", True)
        assert window.dock_registry.is_visible("log") is True
    finally:
        close_window(window)


def test_applying_a_layout_reports_panels_the_window_does_not_have(qapp, tmp_path) -> None:
    window = _make_window(qapp, tmp_path, tmp_path / "settings.json", tmp_path / "layouts.json")
    try:
        layout = NamedLayout(
            name="Ghost",
            state=window.dock_registry.capture("x").state,
            panels=[PanelState("inspector", True, False), PanelState("no_such_panel", True, False)],
        )
        restored, unknown = window.dock_registry.apply(layout)
        assert unknown == ["no_such_panel"]  # reported, never faked
        assert restored == 1  # only the panel the window actually has
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Round-trip through a second window
# ---------------------------------------------------------------------------


def test_a_saved_layout_survives_a_second_window(qapp, tmp_path) -> None:
    settings_path = tmp_path / "settings.json"
    layouts_path = tmp_path / "layouts.json"

    first = _make_window(qapp, tmp_path, settings_path, layouts_path)
    try:
        first.show()
        qapp.processEvents()
        first.dock_registry.set_visible("log", False)
        layout = first.dock_registry.capture("Focus")
        # The capture records what the operator sees: Log hidden, Inspector shown.
        assert layout.panel("log") is not None and layout.panel("log").visible is False
        assert layout.panel("inspector") is not None and layout.panel("inspector").visible is True
        first.layout_store.put(layout)
        first.layout_store.save()
        first._settings.active_layout = "Focus"
        first._settings.save(settings_path)
    finally:
        close_window(first)

    # The layouts file is a real, versioned document on disk.
    data = json.loads(layouts_path.read_text(encoding="utf-8"))
    assert data["format"] == "opcua-workbench-layouts"
    assert "Focus" in [entry["name"] for entry in data["layouts"]]

    second = _make_window(qapp, tmp_path, settings_path, layouts_path)
    try:
        assert "Focus" in second.layout_store.names()
        assert second._settings.active_layout == "Focus"
        # The active layout was applied on startup: the Log is hidden again.
        assert second.dock_registry.is_visible("log") is False
    finally:
        close_window(second)


def test_the_default_layout_is_seeded_once(qapp, tmp_path) -> None:
    layouts_path = tmp_path / "layouts.json"
    window = _make_window(qapp, tmp_path, tmp_path / "settings.json", layouts_path)
    try:
        assert "Default" in window.layout_store.names()
    finally:
        close_window(window)
    # A second window reuses the seeded Default rather than overwriting it.
    again = _make_window(qapp, tmp_path, tmp_path / "settings.json", layouts_path)
    try:
        assert again.layout_store.names().count("Default") == 1
    finally:
        close_window(again)


# ---------------------------------------------------------------------------
# Recovery from a bad file
# ---------------------------------------------------------------------------


def test_a_corrupt_layouts_file_falls_back_to_the_default(qapp, tmp_path) -> None:
    layouts_path = tmp_path / "layouts.json"
    layouts_path.write_text("{ not json at all", encoding="utf-8")

    window = _make_window(qapp, tmp_path, tmp_path / "settings.json", layouts_path)
    try:
        # The window still came up with a usable Default layout...
        assert window.layout_store.get("Default") is not None
        # ...and the corruption was recorded, not swallowed.
        assert any("not valid JSON" in problem for problem in window.layout_store.document.problems)
    finally:
        close_window(window)


def test_a_newer_layouts_file_is_refused_and_recovers(qapp, tmp_path) -> None:
    layouts_path = tmp_path / "layouts.json"
    layouts_path.write_text(
        json.dumps({"format": "opcua-workbench-layouts", "version": 99, "layouts": [{"name": "Future"}]}),
        encoding="utf-8",
    )
    window = _make_window(qapp, tmp_path, tmp_path / "settings.json", layouts_path)
    try:
        assert window.layout_store.get("Future") is None  # the newer document was refused
        assert window.layout_store.get("Default") is not None  # the window still works
        assert any("newer build" in problem for problem in window.layout_store.document.problems)
    finally:
        close_window(window)


def test_a_stale_panel_entry_is_pruned_on_startup(qapp, tmp_path) -> None:
    layouts_path = tmp_path / "layouts.json"
    state = base64.b64encode(b"some-state").decode("ascii")
    layouts_path.write_text(
        json.dumps(
            {
                "format": "opcua-workbench-layouts",
                "version": 1,
                "layouts": [
                    {
                        "name": "Old",
                        "state": state,
                        "window_geometry": state,
                        "panels": [
                            {"panel_id": "inspector", "visible": True},
                            {"panel_id": "retired_panel", "visible": True},
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    window = _make_window(qapp, tmp_path, tmp_path / "settings.json", layouts_path)
    try:
        layout = window.layout_store.get("Old")
        assert layout is not None
        assert [panel.panel_id for panel in layout.panels] == ["inspector"]  # the ghost is gone
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# The honesty contract: a layout change never touches a session
# ---------------------------------------------------------------------------


def test_applying_a_layout_never_touches_a_connected_session(qapp, tmp_path) -> None:
    port = free_port()
    server = start_demo_server(port)
    try:
        window = _make_window(qapp, tmp_path, tmp_path / "settings.json", tmp_path / "layouts.json")
        try:
            connect_window(window, port, qapp)
            service = window.workspace.service
            assert service.is_connected

            # Save an arrangement, hide a panel, then re-apply the saved layout.
            window.layout_store.put(window.dock_registry.capture("Focus"))
            window.layout_store.save()
            window.dock_registry.set_visible("inspector", False)
            window._apply_layout("Focus")
            qapp.processEvents()

            # The session is untouched by any of it.
            assert service.is_connected
            assert window.connection_page.chip.text().startswith("Connected")
        finally:
            close_window(window)
    finally:
        stop_demo_server(server)


def test_hiding_a_panel_never_disconnects_a_session(qapp, tmp_path) -> None:
    port = free_port()
    server = start_demo_server(port)
    try:
        window = _make_window(qapp, tmp_path, tmp_path / "settings.json", tmp_path / "layouts.json")
        try:
            connect_window(window, port, qapp)
            service = window.workspace.service
            assert service.is_connected

            window.dock_registry.set_visible("log", False)
            window.dock_registry.set_visible("inspector", False)
            qapp.processEvents()

            assert service.is_connected
            assert window.connection_page.chip.text().startswith("Connected")
        finally:
            close_window(window)
    finally:
        stop_demo_server(server)
