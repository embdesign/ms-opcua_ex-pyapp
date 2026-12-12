"""The system theme choice resolves to a concrete palette and is offered in settings."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from opcua_workbench import defaults, settings_registry
from opcua_workbench.config import AppSettings
from opcua_workbench.gui.theme import apply_theme, resolve_mode, system_mode


def test_the_system_theme_follows_the_platform_and_falls_back_to_dark(qapp) -> None:
    app = QApplication.instance()
    assert system_mode(app) in {"dark", "light"}
    assert resolve_mode(app, defaults.SYSTEM_THEME) == system_mode(app)
    assert resolve_mode(app, "light") == "light"
    assert resolve_mode(app, "dark") == "dark"
    assert resolve_mode(app, "neon") == "dark"


def test_applying_the_system_theme_records_the_concrete_palette(qapp) -> None:
    app = QApplication.instance()
    try:
        applied = apply_theme(app, defaults.SYSTEM_THEME)
        assert applied == system_mode(app)
        assert app.property("workbench_theme") == applied
        assert app.property("workbench_theme_setting") == defaults.SYSTEM_THEME
    finally:
        apply_theme(app, "dark")


def test_the_theme_setting_offers_system_and_still_refuses_a_bad_choice() -> None:
    choices = settings_registry.setting_spec("theme").choices
    assert choices == defaults.THEMES
    assert defaults.SYSTEM_THEME in choices

    settings = AppSettings()
    problem = settings_registry.apply_value(settings, "theme", defaults.SYSTEM_THEME)
    assert problem is None
    assert settings.theme == defaults.SYSTEM_THEME
    assert settings_registry.apply_value(settings, "theme", "neon") is not None
