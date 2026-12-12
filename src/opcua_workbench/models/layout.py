"""Machine-local layout documents.

A layout is *not* portable: it records dock/editor geometry for this machine only
and is never written into a project file.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..errors import ConfigurationError


@dataclass(slots=True)
class LayoutDocument:
    """One named window layout."""

    name: str
    dock_state: dict[str, Any] = field(default_factory=dict)
    editor_state: dict[str, Any] = field(default_factory=dict)
    active_activity: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "dock_state": dict(self.dock_state),
            "editor_state": dict(self.editor_state),
            "active_activity": self.active_activity,
        }

    @classmethod
    def from_dict(cls, name: str, data: Any) -> LayoutDocument:
        if not isinstance(data, dict):
            raise ConfigurationError(f"Layout {name!r} is not an object.")
        dock_state = data.get("dock_state") or {}
        editor_state = data.get("editor_state") or {}
        if not isinstance(dock_state, dict) or not isinstance(editor_state, dict):
            raise ConfigurationError(f"Layout {name!r} has a malformed state block.")
        return cls(
            name=name,
            dock_state=dict(dock_state),
            editor_state=dict(editor_state),
            active_activity=str(data.get("active_activity") or ""),
        )
