"""The settings registry is the single contract for every persisted setting."""

from __future__ import annotations

from dataclasses import fields

import pytest

from opcua_workbench import defaults, settings_registry
from opcua_workbench.config import AppSettings
from opcua_workbench.errors import ConfigurationError


def test_every_persisted_field_is_described_exactly_once() -> None:
    persisted = {field.name for field in fields(AppSettings)}
    described = settings_registry.described_keys()
    assert len(described) == len(set(described)), "a setting is described twice"
    assert set(described) == persisted


def test_every_description_is_well_formed() -> None:
    for spec in settings_registry.SETTINGS:
        assert spec.kind in settings_registry.KINDS
        assert spec.title and spec.description
        if spec.kind == settings_registry.CHOICE:
            assert spec.choices, f"{spec.key} offers no choice"
            assert spec.editable()
        else:
            assert spec.choices == ()
        if spec.kind == settings_registry.MANAGED:
            assert not spec.editable()


def test_the_theme_choices_come_from_the_shared_defaults() -> None:
    spec = settings_registry.setting_spec("theme")
    assert spec.choices == defaults.THEMES


def test_an_unknown_key_is_refused_by_name() -> None:
    with pytest.raises(ConfigurationError, match="'does_not_exist' is not a setting"):
        settings_registry.setting_spec("does_not_exist")


def test_search_matches_key_title_and_description() -> None:
    assert [spec.key for spec in settings_registry.search("theme")] == ["theme"]
    assert [spec.key for spec in settings_registry.search("colour")] == ["theme"]
    assert [spec.key for spec in settings_registry.search("last_endpoint")] == ["last_endpoint"]
    assert settings_registry.search("") == settings_registry.SETTINGS
    assert settings_registry.search("  ") == settings_registry.SETTINGS


def test_search_can_exclude_advanced_settings() -> None:
    basic = settings_registry.search("", include_advanced=False)
    assert basic
    assert all(not spec.advanced for spec in basic)
    assert len(basic) < len(settings_registry.SETTINGS)


def test_value_text_names_lists_booleans_and_empty_values() -> None:
    settings = AppSettings()
    assert settings_registry.value_text(settings, "auto_reconnect") == "on"
    settings.auto_reconnect = False
    assert settings_registry.value_text(settings, "auto_reconnect") == "off"
    assert settings_registry.value_text(settings, "last_project_path") == ""
    settings.recent_endpoints = ["opc.tcp://a", "opc.tcp://b"]
    assert settings_registry.value_text(settings, "recent_endpoints") == "2 entry/entries"


def test_a_managed_setting_cannot_be_edited_here() -> None:
    settings = AppSettings()
    problem = settings_registry.apply_value(settings, "recent_endpoints", ["opc.tcp://x"])
    assert problem is not None and "managed" in problem
    assert settings.recent_endpoints == []


def test_a_rejected_choice_names_the_choices_and_changes_nothing() -> None:
    settings = AppSettings(theme="dark")
    problem = settings_registry.apply_value(settings, "theme", "neon")
    assert problem == f"Theme must be one of: {', '.join(defaults.THEMES)}."
    assert settings.theme == "dark"


def test_a_boolean_must_be_a_boolean() -> None:
    settings = AppSettings(auto_reconnect=True)
    problem = settings_registry.apply_value(settings, "auto_reconnect", "yes")
    assert problem == "Auto-reconnect must be on or off."
    assert settings.auto_reconnect is True


def test_an_accepted_value_is_written_and_trimmed() -> None:
    settings = AppSettings()
    assert settings_registry.apply_value(settings, "theme", "light") is None
    assert settings.theme == "light"
    assert settings_registry.apply_value(settings, "last_endpoint", "  opc.tcp://x  ") is None
    assert settings.last_endpoint == "opc.tcp://x"
    assert settings_registry.apply_value(settings, "auto_reconnect", False) is None
    assert settings.auto_reconnect is False


def test_a_number_setting_accepts_a_number_and_names_its_bounds() -> None:
    settings = AppSettings()
    assert settings_registry.setting_spec("recording_retention_days").kind == settings_registry.NUMBER

    assert settings_registry.apply_value(settings, "recording_retention_days", "7.5") is None
    assert settings.recording_retention_days == 7.5

    assert (
        settings_registry.apply_value(settings, "recording_retention_days", "soon")
        == "Recording retention age must be a number."
    )
    assert (
        settings_registry.apply_value(settings, "recording_retention_days", "-1")
        == "Recording retention age must be at least 0."
    )
    assert settings.recording_retention_days == 7.5, "a refused value changes nothing"

    assert (
        settings_registry.apply_value(settings, "recording_retention_megabytes", "2.5")
        == "Recording retention size must be a whole number."
    )
    assert settings_registry.apply_value(settings, "recording_retention_megabytes", "250") is None
    assert settings.recording_retention_megabytes == 250
    assert isinstance(settings.recording_retention_megabytes, int)


def test_retention_is_off_until_the_operator_enables_it() -> None:
    settings = AppSettings()
    assert settings_registry.value_text(settings, "recording_retention_enabled") == "off"
    assert settings_registry.apply_value(settings, "recording_retention_enabled", True) is None
    assert settings_registry.value_text(settings, "recording_retention_enabled") == "on"
