"""Named, machine-local window layouts.

Layouts are stored in the configuration directory and are deliberately **not**
part of a project file: geometry belongs to this machine. A corrupt or
incompatible file is quarantined (``<name>.bak``) instead of being deleted, and
the caller falls back to the default layout.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from pathlib import Path

from . import defaults
from .config import config_dir, read_json_document, refuse_newer_version
from .errors import ConfigurationError
from .models import LayoutDocument

_logger = logging.getLogger(__name__)

LAYOUTS_FORMAT = "opcua-workbench-layouts"
LAYOUTS_VERSION = 1


def clean_layout_name(name: str) -> str:
    cleaned = " ".join(str(name or "").split())
    if not cleaned:
        raise ConfigurationError("A layout needs a name.")
    if len(cleaned) > defaults.MAX_LAYOUT_NAME_LENGTH:
        raise ConfigurationError(
            f"A layout name may not exceed {defaults.MAX_LAYOUT_NAME_LENGTH} characters."
        )
    return cleaned


class LayoutStore:
    """Reads and writes all named layouts in one document."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else config_dir() / "layouts.json"

    # -- reading ----------------------------------------------------------
    def load(self) -> dict[str, LayoutDocument]:
        """Return the stored layouts; a corrupt file is quarantined, never deleted."""
        document = read_json_document(self.path)
        if document is None:
            if self.path.exists():
                self._quarantine(ConfigurationError("the file is not a readable JSON object"))
            return {}
        try:
            if document.get("format") != LAYOUTS_FORMAT:
                raise ConfigurationError(f"{self.path} is not a layouts document.")
            refuse_newer_version(
                document, expected=LAYOUTS_VERSION, what="Layouts file", path=self.path
            )
            layouts: dict[str, LayoutDocument] = {}
            block = document.get("layouts") or {}
            if not isinstance(block, dict):
                raise ConfigurationError(f"{self.path} has a malformed layouts block.")
            for name, value in block.items():
                layouts[clean_layout_name(name)] = LayoutDocument.from_dict(str(name), value)
            return layouts
        except ConfigurationError as exc:
            self._quarantine(exc)
            return {}

    def names(self) -> list[str]:
        return sorted(self.load())

    def get(self, name: str) -> LayoutDocument | None:
        return self.load().get(name)

    # -- writing ----------------------------------------------------------
    def save(
        self, document: LayoutDocument, *, valid_dock_ids: Iterable[str] | None = None
    ) -> list[str]:
        """Store one layout, dropping (and returning) unknown dock ids."""
        name = clean_layout_name(document.name)
        stored = self.load()
        dropped: list[str] = []
        if valid_dock_ids is not None:
            allowed = set(valid_dock_ids)
            kept = {}
            for dock_id, state in document.dock_state.items():
                if dock_id in allowed:
                    kept[dock_id] = state
                else:
                    dropped.append(dock_id)
            document = LayoutDocument(
                name=name,
                dock_state=kept,
                editor_state=dict(document.editor_state),
                active_activity=document.active_activity,
            )
        else:
            document = LayoutDocument(
                name=name,
                dock_state=dict(document.dock_state),
                editor_state=dict(document.editor_state),
                active_activity=document.active_activity,
            )
        stored[name] = document
        self._write(stored)
        return sorted(dropped)

    def delete(self, name: str) -> bool:
        stored = self.load()
        if stored.pop(clean_layout_name(name), None) is None:
            return False
        self._write(stored)
        return True

    def reset(self) -> None:
        """Delete every stored layout; the default layout is rebuilt in memory."""
        try:
            self.path.unlink()
        except FileNotFoundError:
            return

    # -- internals --------------------------------------------------------
    def _write(self, layouts: dict[str, LayoutDocument]) -> None:
        payload = {
            "format": LAYOUTS_FORMAT,
            "version": LAYOUTS_VERSION,
            "note": "Machine-local window geometry; never part of a project file.",
            "layouts": {name: document.to_dict() for name, document in sorted(layouts.items())},
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(self.path)

    def _quarantine(self, reason: Exception) -> None:
        if not self.path.exists():
            return
        backup = self.path.with_name(self.path.name + ".bak")
        try:
            self.path.replace(backup)
            _logger.warning("%s is unusable (%s); moved to %s", self.path, reason, backup)
        except OSError as exc:  # pragma: no cover - best effort on a broken filesystem
            _logger.warning("Could not quarantine %s (%s): %s", self.path, reason, exc)
