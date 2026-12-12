"""The settings registry is the single contract for every persisted setting.

The drift tests here fail if ``AppSettings`` grows a field without a registry
entry (or the other way round), or if a declared default disagrees with the
dataclass — the searchable editor can only be trusted when it renders exactly
what is stored.
"""

from __future__ import annotations

from dataclasses import fields

from opcua_workbench.config import AppSettings
from opcua_workbench.settings_registry import (
    CATEGORIES,
    CATEGORY_ADVANCED,
    CATEGORY_BASIC,
    EDITABLE_KINDS,
    KIND_CHOICE,
    KIND_MANAGED,
    LOG_LEVELS,
    SETTINGS,
    SETTINGS_BY_KEY,
    THEME_CHOICES,
    coerce_text,
    defaults,
    get,
    specs,
    validate,
    validate_endpoint,
)


# -- drift tests: the registry *is* AppSettings ------------------------------
def test_registry_keys_match_appsettings_fields() -> None:
    stored = {field.name for field in fields(AppSettings)}
    assert stored == set(SETTINGS_BY_KEY)


def test_registry_defaults_match_appsettings_defaults() -> None:
    factory = AppSettings()
    for spec in SETTINGS:
        actual = getattr(factory, spec.key)
        declared = spec.default
        if isinstance(declared, tuple):  # managed list fields declare () as the empty default
            assert isinstance(actual, list)
            assert list(declared) == actual, spec.key
        else:
            assert declared == actual, spec.key


def test_every_spec_is_classified_and_described() -> None:
    for spec in SETTINGS:
        assert spec.category in CATEGORIES
        assert spec.title and spec.description
        assert spec.kind in EDITABLE_KINDS + (KIND_MANAGED,)
        if spec.kind == KIND_CHOICE:
            assert spec.choices
            assert spec.default in spec.choices


def test_basic_and_advanced_partition_the_registry() -> None:
    basic = {spec.key for spec in specs(CATEGORY_BASIC)}
    advanced = {spec.key for spec in specs(CATEGORY_ADVANCED)}
    assert basic | advanced == set(SETTINGS_BY_KEY)
    assert not (basic & advanced)


def test_managed_settings_are_read_only_and_named() -> None:
    managed = [spec for spec in SETTINGS if spec.kind == KIND_MANAGED]
    assert {spec.key for spec in managed} == {"recent_endpoints", "profiles"}
    for spec in managed:
        assert spec.read_only
        assert not spec.editable
        assert "automatically" in spec.description or "Connection page" in spec.description


def test_get_and_defaults() -> None:
    assert get("theme") is SETTINGS_BY_KEY["theme"]
    assert get("nope") is None
    snapshot = defaults()
    assert snapshot["theme"] == "light"
    assert snapshot["last_export_dir"] == ""  # None renders as empty text
    snapshot["recent_endpoints"].append("x")  # the copy is safe to mutate
    assert defaults()["recent_endpoints"] == []


# -- validation rules ---------------------------------------------------------
def test_endpoint_validator_accepts_scheme_and_empty() -> None:
    assert validate_endpoint("opc.tcp://127.0.0.1:4840") is None
    assert validate_endpoint("opc.https://host:443") is None
    assert validate_endpoint("") is None
    assert validate_endpoint(None) is None
    assert "opc.tcp://" in (validate_endpoint("http://example.com") or "")


def test_endpoint_setting_uses_the_validator() -> None:
    spec = SETTINGS_BY_KEY["last_endpoint"]
    assert validate(spec, "opc.tcp://host:1") is None
    assert validate(spec, "not-an-endpoint") is not None


def test_bool_and_choice_rules() -> None:
    assert validate(SETTINGS_BY_KEY["auto_reconnect"], True) is None
    assert validate(SETTINGS_BY_KEY["auto_reconnect"], "yes") is not None
    assert validate(SETTINGS_BY_KEY["theme"], "dark") is None
    assert validate(SETTINGS_BY_KEY["theme"], "neon") is not None
    assert validate(SETTINGS_BY_KEY["log_level"], "DEBUG") is None
    assert set(THEME_CHOICES) == {"light", "dark", "system"}
    assert "WARNING" in LOG_LEVELS


def test_number_rules_cover_bounds_and_whole_numbers() -> None:
    from opcua_workbench.settings_registry import SettingSpec

    bounded = SettingSpec(
        key="n", title="N", description="d", kind="int", default=5, minimum=1, maximum=10
    )
    assert validate(bounded, 5) is None
    assert validate(bounded, 0) is not None
    assert validate(bounded, 11) is not None
    assert validate(bounded, 5.5) is not None  # not a whole number
    assert validate(bounded, True) is not None  # bool is not a number here
    floaty = SettingSpec(key="f", title="F", description="d", kind="float", default=1.5)
    assert validate(floaty, 2.25) is None
    assert validate(floaty, "x") is not None


def test_managed_kind_never_rejects() -> None:
    spec = SETTINGS_BY_KEY["profiles"]
    assert validate(spec, "whatever the app stored") is None


def test_coerce_text_parses_per_kind() -> None:
    text = SETTINGS_BY_KEY["last_export_dir"]
    assert coerce_text(text, "  ") == (None, None)
    assert coerce_text(text, " /tmp/x ") == ("/tmp/x", None)
    from opcua_workbench.settings_registry import SettingSpec

    number = SettingSpec(key="n", title="N", description="d", kind="int", default=1)
    assert coerce_text(number, "42") == (42, None)
    value, error = coerce_text(number, "abc")
    assert value is None and error is not None
    real = SettingSpec(key="f", title="F", description="d", kind="float", default=1.0)
    assert coerce_text(real, "1.5") == (1.5, None)
    _, error = coerce_text(real, "nope")
    assert error is not None


def test_text_kind_spec_never_rejects_plain_text() -> None:
    spec = SETTINGS_BY_KEY["active_layout"]
    assert validate(spec, "My layout") is None
    assert validate(spec, 3) is not None  # wrong type is still refused


def test_restart_required_is_declared_for_log_level() -> None:
    assert SETTINGS_BY_KEY["log_level"].restart_required
    assert not SETTINGS_BY_KEY["theme"].restart_required
