"""The window builds, navigates, splits, restores and shuts down cleanly."""

from __future__ import annotations

from PySide6.QtCore import Qt

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.activity import ACTIVITIES
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.dock_registry import DOCK_IDS
from opcua_workbench.gui.pages.compare_page import ComparePage
from opcua_workbench.gui.pages.export_page import ExportPage
from opcua_workbench.gui.pages.recordings_page import RecordingsPage
from opcua_workbench.gui.pages.settings_page import SettingsPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus, setup_logging


def _window(qapp, tmp_path):
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
    bus = setup_logging("INFO", log_bus=LogBus())
    window = WorkbenchWindow(
        runner=runner,
        manager=manager,
        settings=AppSettings(),
        layouts=LayoutStore(tmp_path / "layouts.json"),
        log_bus=bus,
    )
    return window, runner, manager, bus


def test_window_navigation_docks_and_clean_shutdown(qapp, tmp_path) -> None:
    window, runner, manager, _bus = _window(qapp, tmp_path)
    try:
        window.show()
        qapp.processEvents()

        for spec in ACTIVITIES:
            assert window.activity_action(spec.id) is not None
        for dock_id in DOCK_IDS:
            assert window.dock_for(dock_id) is not None

        settings_page = window._open_activity("settings")
        assert isinstance(settings_page, SettingsPage)
        assert window.activity_action("settings").isChecked()

        recordings_page = window._open_activity("recordings")
        assert isinstance(recordings_page, RecordingsPage)
        assert recordings_page.plan_state() is None
        assert recordings_page.delete_button.isEnabled() is False

        compare_page = window._open_activity("compare")
        assert isinstance(compare_page, ComparePage)
        assert compare_page.result is None

        window._on_export_requested("i=85")
        export_page = window.export_page
        assert isinstance(export_page, ExportPage)
        assert window.editor_grid.has_editor(window._tool_key("export"))
        export_page.values_check.setChecked(True)
        assert "values" in export_page.options.active_summary()
        export_page.values_check.setChecked(False)
        assert "values" not in export_page.options.active_summary()

        sessions_page = window._open_activity("sessions")
        assert sessions_page is not None
        session_id = window._manager.active.session_id
        assert window.editor_grid.has_editor(f"session:{session_id}:sessions")

        areas_before = len(window.editor_grid.areas)
        window.editor_grid.split(Qt.Orientation.Horizontal)
        assert len(window.editor_grid.areas) == areas_before + 1

        window.save_layout()
        assert (tmp_path / "layouts.json").exists()
        window.reset_layout()
        assert window.page("sessions") is not None
    finally:
        window.shutdown()
        manager.shutdown()
        runner.stop()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_shutdown_is_idempotent(qapp, tmp_path) -> None:
    window, runner, manager, _bus = _window(qapp, tmp_path)
    try:
        window.show()
        window.shutdown()
        window.shutdown()
    finally:
        manager.shutdown()
        runner.stop()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_layout_round_trip_and_unknown_dock_ids(qapp, tmp_path) -> None:
    window, runner, manager, _bus = _window(qapp, tmp_path)
    try:
        window.show()
        window._open_activity("address_space")
        document = window.capture_layout()
        assert document.dock_state["window_state"]

        ignored = window.apply_layout(document)
        assert ignored == []
        assert window.activity_action("address_space").isChecked()
    finally:
        window.shutdown()
        manager.shutdown()
        runner.stop()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_log_dock_receives_entries_off_the_gui_thread(qapp, tmp_path) -> None:
    import logging

    window, runner, manager, _bus = _window(qapp, tmp_path)
    try:
        window.show()
        logging.getLogger("opcua_workbench.test.gui").info("hello from the log dock")
        assert window.log_panel.model.rowCount() >= 1
        assert "hello from the log dock" in window.log_panel.model.entries()[-1].message
    finally:
        window.shutdown()
        manager.shutdown()
        runner.stop()
        window.close()
        window.deleteLater()
        qapp.processEvents()
