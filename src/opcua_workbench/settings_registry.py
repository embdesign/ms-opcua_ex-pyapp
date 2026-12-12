"""One description of every persisted setting.

This module is the single contract between :class:`~opcua_workbench.config.AppSettings`
and the searchable editor: each field is described once (key, title, kind, default,
choices, basic/advanced) and the editor renders this tuple. A key that is not
described here cannot be edited, and a *managed* key (recent endpoints, profiles,
the last project path) is shown read-only because only the code that owns it may
change it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import defaults
from .config import AppSettings
from .errors import ConfigurationError

TEXT = "text"
CHOICE = "choice"
BOOLEAN = "boolean"
MANAGED = "managed"

KINDS = (TEXT, CHOICE, BOOLEAN, MANAGED)

#: Log levels the editor offers (the Log dock filters below the chosen level).
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


@dataclass(frozen=True, slots=True)
class SettingSpec:
    """One persisted setting, described once."""

    key: str
    title: str
    description: str
    kind: str
    choices: tuple[str, ...] = ()
    advanced: bool = False

    def matches(self, text: str) -> bool:
        needle = text.strip().lower()
        if not needle:
            return True
        haystack = f"{self.key} {self.title} {self.description}".lower()
        return needle in haystack

    def editable(self) -> bool:
        return self.kind != MANAGED


SETTINGS: tuple[SettingSpec, ...] = (
    SettingSpec(
        "last_endpoint",
        "Default endpoint",
        "Filled into the Sessions page when the application starts.",
        TEXT,
    ),
    SettingSpec(
        "theme",
        "Theme",
        "Colour palette of the whole window.",
        CHOICE,
        choices=defaults.THEMES,
    ),
    SettingSpec(
        "log_level",
        "Log level",
        "Entries below this level are not shown in the Log dock.",
        CHOICE,
        choices=LOG_LEVELS,
        advanced=True,
    ),
    SettingSpec(
        "auto_reconnect",
        "Auto-reconnect",
        "Reconnect once after a dropped link. A send is never retried for you.",
        BOOLEAN,
        advanced=True,
    ),
    SettingSpec(
        "active_activity",
        "Start activity",
        "Activity opened when no project or layout says otherwise.",
        MANAGED,
        advanced=True,
    ),
    SettingSpec(
        "last_layout",
        "Active layout",
        "Named layout applied while the application starts.",
        MANAGED,
        advanced=True,
    ),
    SettingSpec(
        "last_project_path",
        "Last project",
        "Path of the last project that was opened or saved; informational.",
        MANAGED,
        advanced=True,
    ),
    SettingSpec(
        "recent_endpoints",
        "Recent endpoints",
        "Newest first and bounded. Selecting one only fills the endpoint field.",
        MANAGED,
    ),
    SettingSpec(
        "profiles",
        "Connection profiles",
        "Saved endpoints without credentials; added and removed on the Sessions page.",
        MANAGED,
        advanced=True,
    ),
)

_BY_KEY = {spec.key: spec for spec in SETTINGS}


def setting_spec(key: str) -> SettingSpec:
    """The description of one setting; an unknown key is refused by name."""
    try:
        return _BY_KEY[key]
    except KeyError:
        raise ConfigurationError(f"{key!r} is not a setting of this application.") from None


def described_keys() -> tuple[str, ...]:
    return tuple(spec.key for spec in SETTINGS)


def search(text: str, *, include_advanced: bool = True) -> tuple[SettingSpec, ...]:
    """Settings whose key, title or description contains ``text``."""
    return tuple(
        spec
        for spec in SETTINGS
        if spec.matches(text) and (include_advanced or not spec.advanced)
    )


def current_value(settings: AppSettings, key: str) -> Any:
    """The persisted value of one setting (never invented)."""
    setting_spec(key)
    return getattr(settings, key)


def value_text(settings: AppSettings, key: str) -> str:
    """Text for display; a managed list counts its entries instead of dumping them."""
    value = current_value(settings, key)
    if isinstance(value, list):
        return f"{len(value)} entry/entries"
    if value is None:
        return ""
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value)


def apply_value(settings: AppSettings, key: str, value: Any) -> str | None:
    """Apply one edit; returns a problem text (and changes nothing) when refused."""
    spec = setting_spec(key)
    if not spec.editable():
        return f"{spec.title} is managed by the application and cannot be edited here."
    if spec.kind == BOOLEAN:
        if not isinstance(value, bool):
            return f"{spec.title} must be on or off."
        setattr(settings, key, value)
        return None
    text = "" if value is None else str(value).strip()
    if spec.kind == CHOICE:
        if text not in spec.choices:
            return f"{spec.title} must be one of: {', '.join(spec.choices)}."
        setattr(settings, key, text)
        return None
    setattr(settings, key, text)
    return None


__all__ = [
    "BOOLEAN",
    "CHOICE",
    "KINDS",
    "LOG_LEVELS",
    "MANAGED",
    "SETTINGS",
    "TEXT",
    "SettingSpec",
    "apply_value",
    "current_value",
    "described_keys",
    "search",
    "setting_spec",
    "value_text",
]
