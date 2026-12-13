"""The settings registry: every persisted setting, described exactly once.

``AppSettings`` is the storage; this module is the *contract*: one entry per
persisted field with a key, a type, a default, a Basic/Advanced classification
and the text the settings editor shows. The searchable editor
(``gui/settings_dialog.py``) renders this registry and never invents its own
keys; a drift test (``tests/unit/test_settings_registry.py``) fails if a field
is added to ``AppSettings`` without an entry here, or if a declared default
disagrees with the dataclass.

This module is Qt-free and asyncua-free: it describes settings, it never
applies them. Values are validated here so the editor and any future loader
share one rule set.

Two kinds are deliberately **managed**: ``recent_endpoints`` and ``profiles``
are maintained by the application (a successful connect, the Connection page),
not by the operator typing into a form. They appear in the editor as read-only
rows that say who owns them — never as an editable field an operator could
corrupt.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .defaults import (
    DEFAULT_GUARDED_OPERATIONS_ENABLED,
    DEFAULT_RECORDING_BATCH_SIZE,
    DEFAULT_RECORDING_FLUSH_INTERVAL_MS,
    DEFAULT_RECORDING_MAX_AGE_DAYS,
    DEFAULT_RECORDING_MAX_TOTAL_MEGABYTES,
    DEFAULT_RECORDING_QUEUE_ITEMS,
    MAX_RECORDING_BATCH_SIZE,
    MAX_RECORDING_FLUSH_INTERVAL_MS,
    MAX_RECORDING_MAX_AGE_DAYS,
    MAX_RECORDING_MAX_TOTAL_MEGABYTES,
    MAX_RECORDING_QUEUE_ITEMS,
    MIN_RECORDING_BATCH_SIZE,
    MIN_RECORDING_FLUSH_INTERVAL_MS,
    MIN_RECORDING_QUEUE_ITEMS,
)

CATEGORY_BASIC = "Basic"
CATEGORY_ADVANCED = "Advanced"
CATEGORIES = (CATEGORY_BASIC, CATEGORY_ADVANCED)

KIND_BOOL = "bool"
KIND_TEXT = "text"
KIND_CHOICE = "choice"
KIND_INT = "int"
KIND_FLOAT = "float"
KIND_MANAGED = "managed"
#: Kinds the settings editor renders as an input; managed kinds render a note.
EDITABLE_KINDS = (KIND_BOOL, KIND_TEXT, KIND_CHOICE, KIND_INT, KIND_FLOAT)

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
THEME_CHOICES = ("light", "dark", "system")

#: Extra validation a kind cannot express (e.g. an endpoint URL scheme).
Validator = Callable[[Any], "str | None"]


def validate_endpoint(value: Any) -> str | None:
    """An endpoint must name the OPC UA TCP scheme; empty means 'not set'."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        return "must be text"
    if not value.startswith(("opc.tcp://", "opc.https://")):
        return "must start with opc.tcp:// or opc.https://"
    return None


@dataclass(frozen=True, slots=True)
class SettingSpec:
    """One persisted setting as the editor and the validators know it."""

    key: str
    title: str
    description: str
    kind: str
    default: Any
    category: str = CATEGORY_BASIC
    #: For KIND_CHOICE: the only accepted values.
    choices: tuple[str, ...] = ()
    #: For KIND_INT / KIND_FLOAT: inclusive bounds (None = unbounded).
    minimum: float | None = None
    maximum: float | None = None
    #: True when changing this setting only takes effect on the next start.
    restart_required: bool = False
    #: Managed keys are shown but never edited here (the application owns them).
    read_only: bool = False
    #: Optional kind-independent check; returns error text or None.
    validator: Validator | None = field(default=None, compare=False)

    @property
    def editable(self) -> bool:
        return not self.read_only and self.kind in EDITABLE_KINDS

    def display_default(self) -> Any:
        """The default as the editor shows it (``None`` renders as empty text)."""
        if self.kind == KIND_TEXT and self.default is None:
            return ""
        if isinstance(self.default, tuple):
            return list(self.default)
        return self.default


def _endpoint_spec() -> SettingSpec:
    return SettingSpec(
        key="last_endpoint",
        title="Default endpoint URL",
        description="The address the Connection page starts with on a new session.",
        kind=KIND_TEXT,
        default="opc.tcp://127.0.0.1:4840",
        validator=validate_endpoint,
    )


#: Every persisted ``AppSettings`` field, in editor order. The drift test in
#: ``tests/unit/test_settings_registry.py`` pins that this set equals the
#: dataclass fields; adding a setting means adding an entry here.
SETTINGS: tuple[SettingSpec, ...] = (
    _endpoint_spec(),
    SettingSpec(
        key="auto_reconnect",
        title="Reconnect after a dropped link",
        description="Keep retrying when the connection drops instead of releasing the session.",
        kind=KIND_BOOL,
        default=True,
    ),
    SettingSpec(
        key="theme",
        title="Appearance",
        description="Light, dark, or follow the system palette.",
        kind=KIND_CHOICE,
        default="light",
        choices=THEME_CHOICES,
    ),
    SettingSpec(
        key="show_tab_descriptions",
        title="Show full page descriptions",
        description="Expand every page description instead of its one-line summary.",
        kind=KIND_BOOL,
        default=False,
    ),
    SettingSpec(
        key="guarded_operations_enabled",
        title="Allow guarded operations",
        description=(
            "Master enable for every operation that can change a server: value and "
            "metadata writes, method calls, node creation/deletion, device-file writes, "
            "history updates and sequence runs. While off, those send controls stay "
            "disabled and the headless commands refuse to send; previews and dry runs "
            "keep working. Each send still asks for its own confirmation."
        ),
        kind=KIND_BOOL,
        default=DEFAULT_GUARDED_OPERATIONS_ENABLED,
    ),
    SettingSpec(
        key="log_level",
        title="Log level",
        description="Verbosity of the application log.",
        kind=KIND_CHOICE,
        default="INFO",
        choices=LOG_LEVELS,
        category=CATEGORY_ADVANCED,
        restart_required=True,
    ),
    SettingSpec(
        key="active_layout",
        title="Window layout",
        description="The named layout the window last showed. Layouts are saved per machine.",
        kind=KIND_TEXT,
        default="Default",
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="last_export_dir",
        title="Last export folder",
        description="Where the save dialogs start looking for exports.",
        kind=KIND_TEXT,
        default=None,
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="last_project_path",
        title="Last project file",
        description="The project the Open dialog starts from.",
        kind=KIND_TEXT,
        default=None,
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="recording_directory",
        title="Recording folder",
        description=(
            "Folder new recordings are written to. Empty uses the recordings folder "
            "next to the settings file."
        ),
        kind=KIND_TEXT,
        default=None,
    ),
    SettingSpec(
        key="recording_queue_capacity",
        title="Recording queue size",
        description=(
            "Rows the recording writer may hold in memory. A full queue drops the "
            "newest rows and records the loss as gap evidence — never silently."
        ),
        kind=KIND_INT,
        default=DEFAULT_RECORDING_QUEUE_ITEMS,
        minimum=MIN_RECORDING_QUEUE_ITEMS,
        maximum=MAX_RECORDING_QUEUE_ITEMS,
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="recording_batch_size",
        title="Recording batch size",
        description="Rows one committed batch carries. Smaller batches commit sooner.",
        kind=KIND_INT,
        default=DEFAULT_RECORDING_BATCH_SIZE,
        minimum=MIN_RECORDING_BATCH_SIZE,
        maximum=MAX_RECORDING_BATCH_SIZE,
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="recording_flush_interval_ms",
        title="Recording flush interval (ms)",
        description="Milliseconds an open batch waits before it is committed.",
        kind=KIND_FLOAT,
        default=DEFAULT_RECORDING_FLUSH_INTERVAL_MS,
        minimum=MIN_RECORDING_FLUSH_INTERVAL_MS,
        maximum=MAX_RECORDING_FLUSH_INTERVAL_MS,
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="recording_prune_enabled",
        title="Automatic recording retention",
        description=(
            "When on, opening a recording may delete stopped segments older than the age "
            "budget or beyond the size budget. Off by default: retention is manual."
        ),
        kind=KIND_BOOL,
        default=False,
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="recording_max_age_days",
        title="Recording age budget (days)",
        description="How old a stopped segment must be before the opt-in retention pass may delete it.",
        kind=KIND_INT,
        default=DEFAULT_RECORDING_MAX_AGE_DAYS,
        minimum=1,
        maximum=MAX_RECORDING_MAX_AGE_DAYS,
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="recording_max_total_megabytes",
        title="Recording size budget (MB)",
        description=(
            "Largest a recording file may grow before the opt-in retention pass deletes "
            "the oldest stopped segments to fit."
        ),
        kind=KIND_INT,
        default=DEFAULT_RECORDING_MAX_TOTAL_MEGABYTES,
        minimum=1,
        maximum=MAX_RECORDING_MAX_TOTAL_MEGABYTES,
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="last_recording_path",
        title="Last opened recording",
        description="The recording the Recordings page starts from. Opening it stays an operator action.",
        kind=KIND_TEXT,
        default=None,
        category=CATEGORY_ADVANCED,
    ),
    SettingSpec(
        key="recent_endpoints",
        title="Recent endpoints",
        description="Maintained automatically: successful connections, newest first.",
        kind=KIND_MANAGED,
        default=(),
        category=CATEGORY_ADVANCED,
        read_only=True,
    ),
    SettingSpec(
        key="profiles",
        title="Connection profiles",
        description="Maintained by the Connection page: save a profile there, not here.",
        kind=KIND_MANAGED,
        default=(),
        category=CATEGORY_ADVANCED,
        read_only=True,
    ),
)

SETTINGS_BY_KEY: dict[str, SettingSpec] = {spec.key: spec for spec in SETTINGS}


def get(key: str) -> SettingSpec | None:
    return SETTINGS_BY_KEY.get(key)


def specs(category: str | None = None) -> list[SettingSpec]:
    if category is None:
        return list(SETTINGS)
    return [spec for spec in SETTINGS if spec.category == category]


def defaults() -> dict[str, Any]:
    """The registry's view of the factory settings (a copy, safe to mutate)."""
    return {spec.key: spec.display_default() for spec in SETTINGS}


def validate(spec: SettingSpec, value: Any) -> str | None:
    """Return error text for ``value``, or ``None`` when it is acceptable."""
    if spec.kind == KIND_MANAGED:
        return None  # never edited here; whatever the application stored is its business
    if spec.kind == KIND_BOOL:
        if not isinstance(value, bool):
            return "must be true or false"
    elif spec.kind == KIND_TEXT:
        if not isinstance(value, (str, type(None))):
            return "must be text"
    elif spec.kind == KIND_CHOICE:
        if not isinstance(value, str) or value not in spec.choices:
            return f"must be one of: {', '.join(spec.choices)}"
    elif spec.kind in (KIND_INT, KIND_FLOAT):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return "must be a number"
        if spec.kind == KIND_INT and float(value) != int(value):
            return "must be a whole number"
        if spec.minimum is not None and value < spec.minimum:
            return f"must be at least {spec.minimum:g}"
        if spec.maximum is not None and value > spec.maximum:
            return f"must be at most {spec.maximum:g}"
    else:  # pragma: no cover - a new kind without a rule fails the tests
        return f"unknown setting kind '{spec.kind}'"
    if spec.validator is not None:
        return spec.validator(value)
    return None


def coerce_text(spec: SettingSpec, raw: str) -> tuple[Any, str | None]:
    """Parse a widget's text into the spec's type; return (value, error)."""
    text = raw.strip()
    if spec.kind == KIND_TEXT:
        return (text or None), None
    if spec.kind == KIND_INT:
        try:
            return int(text), None
        except ValueError:
            return None, f"'{raw}' is not a whole number"
    if spec.kind == KIND_FLOAT:
        try:
            return float(text), None
        except ValueError:
            return None, f"'{raw}' is not a number"
    return text, None  # pragma: no cover - only editable text kinds reach here
