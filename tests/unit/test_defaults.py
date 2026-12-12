"""Defaults are sane and unique."""

from __future__ import annotations

from opcua_workbench import defaults


def test_endpoint_and_identity_defaults_are_usable() -> None:
    assert defaults.DEFAULT_ENDPOINT_URL.startswith("opc.tcp://")
    assert defaults.DEFAULT_APPLICATION_URI.startswith("urn:")


def test_browse_and_log_bounds_are_positive() -> None:
    assert defaults.DEFAULT_MAX_REFERENCES_PER_NODE > 0
    assert defaults.DEFAULT_BROWSE_BATCH_SIZE > 0
    assert defaults.DEFAULT_LOG_KEEP_ROWS >= 100


def test_themes_include_dark_and_light() -> None:
    assert "dark" in defaults.THEMES
    assert "light" in defaults.THEMES
    assert defaults.DEFAULT_THEME in defaults.THEMES


def test_layout_name_bound_is_reasonable() -> None:
    assert 10 <= defaults.MAX_LAYOUT_NAME_LENGTH <= 200
