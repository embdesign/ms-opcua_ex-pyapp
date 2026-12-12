"""Named window layouts: one JSON document of saved workbench arrangements.

A layout records *window arrangement only*: the dock state (which panels are
visible, floating and where they sit) and the window geometry, both as opaque
base64 strings produced by Qt. This module never interprets those strings and
never touches Qt — the GUI captures and applies them, this module stores them.

Layouts are **machine-local** like every other piece of UI state: they live in
the application config directory next to ``settings.json`` and are never
written into a project file. A project opened on another machine brings
sessions and editors, not this operator's window arrangement.

Honesty rules:

* a corrupt or unreadable file yields the default document plus an explicit
  ``problems`` entry — the operator is told, never silently reset;
* a document written by a newer build is **refused** (its binary state blobs
  cannot be trusted), also reported as a problem;
* oversized or malformed entries are dropped with a problem, never half-applied.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import assert_no_secrets, config_dir
from .defaults import (
    MAX_LAYOUT_NAME_LENGTH,
    MAX_LAYOUT_STATE_CHARS,
    MAX_NAMED_LAYOUTS,
)

_logger = logging.getLogger(__name__)

LAYOUTS_FORMAT = "opcua-workbench-layouts"
LAYOUTS_VERSION = 2
#: Version 1 (docks and geometry only) stays loadable: its layouts simply carry
#: no pane state, which the window reads as "keep the current arrangement".
LAYOUTS_FIRST_VERSION = 1
LAYOUTS_FILE_NAME = "layouts.json"

#: The layout the window falls back to when nothing else is available. It is a
#: regular entry: the GUI captures the factory arrangement into it on first run.
DEFAULT_LAYOUT_NAME = "Default"

_NEWER_BUILD = "written by a newer build"


class LayoutError(ValueError):
    """A layout document could not be parsed or was refused."""


def layouts_path() -> Path:
    """Machine-local path of the named-layouts document."""
    return config_dir() / LAYOUTS_FILE_NAME


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class PanelState:
    """One panel's visibility in a layout (the dock's id, not its title)."""

    panel_id: str
    visible: bool = True
    floating: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PanelState:
        data = data if isinstance(data, dict) else {}
        return cls(
            panel_id=str(data.get("panel_id", "")).strip(),
            visible=bool(data.get("visible", True)),
            floating=bool(data.get("floating", False)),
        )


@dataclass(slots=True)
class PaneState:
    """The editor-grid arrangement: how the central panes are split.

    Only the *shape* is stored — the orientation and each pane's relative size.
    Which session sits in which pane is never persisted: sessions are opened per
    run, and a layout must not pretend to restore a device connection.
    """

    orientation: str = "horizontal"  # horizontal | vertical
    sizes: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PaneState:
        data = data if isinstance(data, dict) else {}
        orientation = str(data.get("orientation", "horizontal")).strip().lower()
        if orientation not in ("horizontal", "vertical"):
            orientation = "horizontal"
        raw_sizes = data.get("sizes", [])
        sizes: list[int] = []
        if isinstance(raw_sizes, list):
            for item in raw_sizes:
                try:
                    size = int(item)
                except (TypeError, ValueError):
                    continue
                if size > 0:
                    sizes.append(size)
        return cls(orientation=orientation, sizes=sizes)


@dataclass(slots=True)
class NamedLayout:
    """One saved arrangement.

    ``state`` and ``window_geometry`` are opaque base64 blobs from Qt's
    ``saveState``/``saveGeometry``; this module only bounds and validates them
    as base64, never decodes their meaning.
    """

    name: str
    state: str = ""
    window_geometry: str = ""
    panels: list[PanelState] = field(default_factory=list)
    panes: PaneState | None = None
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["panels"] = [panel.to_dict() for panel in self.panels]
        data["panes"] = self.panes.to_dict() if self.panes is not None else None
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any], problems: list[str] | None = None) -> NamedLayout:
        data = data if isinstance(data, dict) else {}
        panels: list[PanelState] = []
        raw_panels = data.get("panels", [])
        if isinstance(raw_panels, list):
            for item in raw_panels:
                if isinstance(item, dict):
                    panel = PanelState.from_dict(item)
                    if panel.panel_id:
                        panels.append(panel)
        name = str(data.get("name", "")).strip()
        state = _as_base64_text(data.get("state", ""))
        geometry = _as_base64_text(data.get("window_geometry", ""))
        raw_panes = data.get("panes")
        panes = PaneState.from_dict(raw_panes) if isinstance(raw_panes, dict) else None
        if problems is not None:
            if data.get("state") and not state:
                problems.append(f"Layout '{name}': its dock state was not usable and was dropped.")
            if data.get("window_geometry") and not geometry:
                problems.append(f"Layout '{name}': its window geometry was not usable and was dropped.")
            if raw_panes is not None and panes is None:
                problems.append(f"Layout '{name}': its pane arrangement was not usable and was dropped.")
        return cls(
            name=name,
            state=state,
            window_geometry=geometry,
            panels=panels,
            panes=panes,
            updated_at=str(data.get("updated_at", "")),
        )

    def panel(self, panel_id: str) -> PanelState | None:
        for panel in self.panels:
            if panel.panel_id == panel_id:
                return panel
        return None


@dataclass(slots=True)
class LayoutDocument:
    """The persisted set of named layouts plus recovery notes."""

    layouts: list[NamedLayout] = field(default_factory=list)
    #: Human-readable recovery notes from the last load (never silently empty
    #: after a repair: every dropped or refused entry is named here).
    problems: list[str] = field(default_factory=list)

    def get(self, name: str) -> NamedLayout | None:
        for layout in self.layouts:
            if layout.name == name:
                return layout
        return None

    def names(self) -> list[str]:
        return [layout.name for layout in self.layouts]


def default_document() -> LayoutDocument:
    """The document used when nothing valid could be read."""
    return LayoutDocument()


# ---------------------------------------------------------------------------
# Parsing and serialisation
# ---------------------------------------------------------------------------


def _as_base64_text(value: Any) -> str:
    """Return ``value`` if it is a valid base64 string, else ``""``.

    Qt's state blobs are ASCII base64; anything else cannot be applied and is
    dropped (the caller records the problem).
    """
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text:
        return ""
    if len(text) > MAX_LAYOUT_STATE_CHARS:
        return ""
    try:
        base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return ""
    return text


def _known(data: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    """Filter unknown keys so a newer build cannot inject fields."""
    return {key: value for key, value in data.items() if key in allowed}


def parse_document(data: Any) -> LayoutDocument:
    """Build a document from parsed JSON.

    Raises :class:`LayoutError` when the document is structurally unusable or
    was written by a newer build (its opaque state blobs cannot be trusted).
    Individual bad *entries* are not fatal here; :class:`LayoutStore` filters
    them with a problem note so one broken layout cannot hide the good ones.
    """
    if not isinstance(data, dict):
        raise LayoutError("the layouts file is not a JSON object")
    version = data.get("version", LAYOUTS_VERSION)
    try:
        version = int(version)
    except (TypeError, ValueError):
        raise LayoutError("the layouts file has no usable version") from None
    if version > LAYOUTS_VERSION:
        raise LayoutError(
            f"the layouts file is format version {version} ({_NEWER_BUILD}); "
            f"this build understands version {LAYOUTS_VERSION}"
        )
    if version < LAYOUTS_FIRST_VERSION:
        raise LayoutError(
            f"the layouts file is format version {version}, which this build no longer reads "
            f"(it understands {LAYOUTS_FIRST_VERSION} to {LAYOUTS_VERSION})"
        )
    if data.get("format", LAYOUTS_FORMAT) != LAYOUTS_FORMAT:
        raise LayoutError("the layouts file is not an OPC UA Workbench layouts document")
    raw_layouts = data.get("layouts", [])
    if not isinstance(raw_layouts, list):
        raise LayoutError("the layouts file has no layouts list")
    layouts: list[NamedLayout] = []
    problems: list[str] = []
    for item in raw_layouts:
        if not isinstance(item, dict):
            problems.append("A layout entry was not an object and was dropped.")
            continue
        layout = NamedLayout.from_dict(
            _known(item, {"name", "state", "window_geometry", "panels", "panes", "updated_at"}), problems
        )
        if layout.name:
            layouts.append(layout)
        else:
            problems.append("A layout entry had no name and was dropped.")
    return LayoutDocument(layouts=layouts, problems=problems)


def save_document(document: LayoutDocument, path: Path | str | None = None) -> None:
    """Atomically write the document (temp file + replace) after a secret check."""
    target = Path(path) if path is not None else layouts_path()
    payload: dict[str, Any] = {
        "format": LAYOUTS_FORMAT,
        "version": LAYOUTS_VERSION,
        "note": (
            "Window arrangement only: dock state and geometry as opaque base64. "
            "Machine-local; never part of a project file."
        ),
        "layouts": [layout.to_dict() for layout in document.layouts],
    }
    assert_no_secrets(payload, context=str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(target)


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


def sanitize_name(name: str) -> str:
    """Normalise a layout name: NFC, collapsed whitespace, bounded length."""
    text = unicodedata.normalize("NFC", str(name or "")).strip()
    text = " ".join(text.split())
    return text[:MAX_LAYOUT_NAME_LENGTH]


def _stamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class LayoutStore:
    """The named-layouts document, loaded once and saved on change.

    ``load()`` never raises: a corrupt file yields the default document and an
    explicit ``problems`` entry so the window can tell the operator what
    happened instead of silently starting over.
    """

    def __init__(self, path: Path | str | None = None) -> None:
        self._path = Path(path) if path is not None else layouts_path()
        self._document = default_document()
        self._loaded = False

    @property
    def path(self) -> Path:
        return self._path

    @property
    def document(self) -> LayoutDocument:
        if not self._loaded:
            self.load()
        return self._document

    # -- persistence -------------------------------------------------------
    def load(self) -> LayoutDocument:
        self._loaded = True
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self._document = default_document()
            return self._document
        except OSError as exc:
            _logger.warning("Layouts %s could not be read: %s", self._path, exc)
            self._document = LayoutDocument(problems=[f"{self._path.name} could not be read ({exc})."])
            return self._document
        try:
            data = json.loads(raw)
        except ValueError as exc:
            _logger.warning("Layouts %s is not valid JSON (%s)", self._path, exc)
            self._document = LayoutDocument(problems=[f"{self._path.name} is not valid JSON ({exc})."])
            return self._document
        try:
            self._document = parse_document(data)
        except LayoutError as exc:
            _logger.warning("Layouts %s refused: %s", self._path, exc)
            self._document = LayoutDocument(problems=[f"{self._path.name} refused: {exc}."])
            return self._document
        return self._document

    def save(self) -> None:
        try:
            save_document(self.document, self._path)
        except OSError as exc:  # pragma: no cover - disk failures are environmental
            _logger.warning("Layouts %s could not be saved: %s", self._path, exc)
            self.document.problems.append(f"{self._path.name} could not be saved ({exc}).")

    # -- edits ---------------------------------------------------------------
    def names(self) -> list[str]:
        return self.document.names()

    def get(self, name: str) -> NamedLayout | None:
        return self.document.get(name)

    def put(self, layout: NamedLayout) -> str | None:
        """Insert or replace one layout, keeping the set bounded.

        Returns a problem string when the store had to evict another layout to
        respect :data:`MAX_NAMED_LAYOUTS`, so the caller can say so out loud.
        """
        name = sanitize_name(layout.name)
        if not name:
            return "A layout needs a name."
        layout.name = name
        if not layout.updated_at:
            layout.updated_at = _stamp()
        document = self.document
        existing = document.get(name)
        if existing is not None:
            document.layouts.remove(existing)
        evicted: str | None = None
        while len(document.layouts) >= MAX_NAMED_LAYOUTS:
            victim = next((item for item in document.layouts if item.name != name), None)
            if victim is None:  # pragma: no cover - only if every entry shares the name
                break
            document.layouts.remove(victim)
            evicted = victim.name
        document.layouts.append(layout)
        if evicted is not None:
            message = (
                f"The layout '{evicted}' was removed to keep the saved layouts at "
                f"{MAX_NAMED_LAYOUTS}; layouts are saved in the order they were added."
            )
            document.problems.append(message)
            return message
        return None

    def remove(self, name: str) -> bool:
        document = self.document
        layout = document.get(name)
        if layout is None:
            return False
        document.layouts.remove(layout)
        return True

    def prune(self, known_panel_ids: set[str]) -> list[str]:
        """Drop panel entries no longer registered; return the dropped ids.

        A layout saved by an older build may name panels this build no longer
        has; applying such a layout must not resurrect or fake them, so the
        stale entries are removed and named.
        """
        dropped: list[str] = []
        for layout in self.document.layouts:
            kept = []
            for panel in layout.panels:
                if panel.panel_id in known_panel_ids:
                    kept.append(panel)
                else:
                    dropped.append(f"{layout.name}/{panel.panel_id}")
            layout.panels = kept
        return dropped
