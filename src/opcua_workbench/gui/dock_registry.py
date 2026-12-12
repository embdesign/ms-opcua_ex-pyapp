"""The dock registry: the window's panels, captured and applied as a unit.

The workbench's panels (Inspector, Log, and every panel added later) register
here once, by stable id. The registry is the *only* place that calls
``QMainWindow.saveState``/``restoreState`` and ``saveGeometry``/``restoreGeometry``:
a named layout is exactly one capture from this registry, and applying a layout
goes back through the same door. That keeps the persistence honest — what is
saved is what the window can actually restore.

Applying a layout touches docks and geometry only. It never connects,
disconnects, subscribes, stops recording or otherwise touches a session —
hiding or moving a panel is a display decision, and that is an explicit test.
"""

from __future__ import annotations

import base64
import binascii
import logging
from dataclasses import dataclass

from PySide6.QtCore import QByteArray
from PySide6.QtWidgets import QDockWidget, QMainWindow

from ..layouts import NamedLayout, PanelState

_logger = logging.getLogger(__name__)


@dataclass(slots=True)
class DockSpec:
    """One registered panel: a stable id, an operator title and the widget."""

    panel_id: str
    title: str
    dock: QDockWidget


def _encode(blob: QByteArray) -> str:
    return base64.b64encode(bytes(blob)).decode("ascii")


def _decode(text: str) -> QByteArray | None:
    if not text:
        return None
    try:
        return QByteArray(base64.b64decode(text, validate=True))
    except (binascii.Error, ValueError):  # pragma: no cover - store validates on load
        _logger.warning("A saved layout carried a state blob that was not base64; skipped.")
        return None


class DockRegistry:
    """Every dock the window offers, addressable by id."""

    def __init__(self, window: QMainWindow) -> None:
        self._window = window
        self._docks: dict[str, DockSpec] = {}

    # -- registration ------------------------------------------------------
    def register(self, panel_id: str, title: str, dock: QDockWidget) -> DockSpec:
        """Register one panel. Ids are stable and must be unique."""
        if panel_id in self._docks:
            raise ValueError(f"dock id '{panel_id}' is already registered")
        spec = DockSpec(panel_id=panel_id, title=title, dock=dock)
        self._docks[panel_id] = spec
        return spec

    def unregister(self, panel_id: str) -> None:
        self._docks.pop(panel_id, None)

    def specs(self) -> list[DockSpec]:
        return list(self._docks.values())

    def panel_ids(self) -> set[str]:
        return set(self._docks)

    def dock(self, panel_id: str) -> QDockWidget | None:
        spec = self._docks.get(panel_id)
        return spec.dock if spec is not None else None

    def is_visible(self, panel_id: str) -> bool:
        """Whether the operator has hidden the panel (``isHidden`` semantics).

        ``isVisible()`` is false for every dock of a window that was never
        shown; ``isHidden()`` is the honest question here — did someone hide
        this panel?
        """
        dock = self.dock(panel_id)
        return bool(dock is not None and not dock.isHidden())

    def set_visible(self, panel_id: str, visible: bool) -> None:
        """Show or hide one panel. A display decision only: no session is touched."""
        dock = self.dock(panel_id)
        if dock is None:
            return
        dock.setVisible(bool(visible))

    # -- capture / apply -----------------------------------------------------
    def capture(self, name: str) -> NamedLayout:
        """Snapshot the current arrangement as a layout record.

        Visibility is captured with ``isHidden`` semantics — "did the operator
        hide this panel?" — so a capture taken before the window is first
        exposed still records the shipped panels as shown.
        """
        panels = [
            PanelState(
                panel_id=spec.panel_id,
                visible=not spec.dock.isHidden(),
                floating=spec.dock.isFloating(),
            )
            for spec in self._docks.values()
        ]
        return NamedLayout(
            name=name,
            state=_encode(self._window.saveState()),
            window_geometry=_encode(self._window.saveGeometry()),
            panels=panels,
        )

    def apply(self, layout: NamedLayout) -> tuple[int, list[str]]:
        """Apply one layout; return (panels restored, ids the layout named but the window lacks).

        Panels the layout does not name keep their current state; panels the
        window does not have are reported, never faked. The window geometry is
        restored only when the layout carries one.
        """
        state = _decode(layout.state)
        if state is not None:
            self._window.restoreState(state)
        geometry = _decode(layout.window_geometry)
        if geometry is not None:
            self._window.restoreGeometry(geometry)
        unknown: list[str] = []
        restored = 0
        for panel in layout.panels:
            dock = self.dock(panel.panel_id)
            if dock is None:
                unknown.append(panel.panel_id)
                continue
            dock.setVisible(bool(panel.visible))
            if panel.visible and panel.floating:
                dock.float()
            restored += 1
        return restored, unknown
