"""The searchable settings editor, rendered from the registry."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from opcua_workbench import settings_registry
from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.settings_page import SettingsPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.gui.theme import apply_theme
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus


def test_settings_are_searchable_editable_and_managed_rows_are_read_only(
    qapp, tmp_path
) -> None:
    runner = AsyncRunner()
    window = None
    manager = None
    try:
        runner.start()
        manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
        settings = AppSettings()
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=settings,
            layouts=LayoutStore(tmp_path / "layouts.json"),
            log_bus=LogBus(),
        )
        window.show()
        qapp.processEvents()

        page = window._open_activity("settings")
        assert isinstance(page, SettingsPage)

        # Basic view: no advanced setting is listed until it is asked for.
        basic = page.visible_keys()
        assert basic and "theme" in basic
        assert not set(basic) & {spec.key for spec in settings_registry.SETTINGS if spec.advanced}

        page.advanced_check.setChecked(True)
        assert set(page.visible_keys()) == set(settings_registry.described_keys())

        # Search narrows the list and keeps the description visible.
        page.search_edit.setText("colour")
        assert page.visible_keys() == ["theme"]
        assert "Colour palette" in page.description_label.text()

        # A choice is edited and applied; the theme is applied at once.
        assert page.choice_combo.currentText() == "dark"
        page.choice_combo.setCurrentText("light")
        assert page.apply() is True
        assert settings.theme == "light"
        assert "applied now and saved" in page.status_label.text()
        assert AppSettings.path().exists()
        assert QApplication.instance().property("workbench_theme") == "light"

        # A managed value is shown, never offered for editing.
        page.search_edit.setText("recent_endpoints")
        assert page.visible_keys() == ["recent_endpoints"]
        assert page.managed_value.isVisibleTo(page)
        assert not page.apply_button.isEnabled()
        assert page.apply() is False

        # An unknown key cannot be reached through the editor at all.
        page.search_edit.setText("no such setting")
        assert page.visible_keys() == []
        assert not page.apply_button.isEnabled()
    finally:
        apply_theme(QApplication.instance(), "dark")
        if window is not None:
            window.shutdown()
        if manager is not None:
            manager.shutdown()
        runner.stop()
        if window is not None:
            window.close()
            window.deleteLater()
        qapp.processEvents()
