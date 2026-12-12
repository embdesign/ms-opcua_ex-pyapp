"""Keyboard focus cycling across the window regions.

``F6`` walks the visible regions of the window — the activity bar, the active
editor page and the visible docks — and wraps around. A hidden dock is skipped, so
the cycle never parks focus in a panel the operator cannot see. This module only
moves focus: it never connects, disconnects, subscribes or sends.
"""

from __future__ import annotations

from PySide6.QtWidgets import QApplication, QWidget

#: Order the cycle walks; the window supplies the widgets that exist.
REGIONS = ("activity_bar", "editor", "inspector", "log")


def is_visible_region(widget: QWidget | None) -> bool:
    """A dock counts only while it is actually shown; pages always count."""
    return widget is not None and widget.isVisible()


def focus_candidates(window) -> list[QWidget]:
    """The visible regions of ``window`` in cycle order."""
    candidates: list[QWidget] = []
    bar = getattr(window, "activity_bar", None)
    if is_visible_region(bar):
        candidates.append(bar)
    page = _active_page(window)
    if page is not None:
        candidates.append(page)
    for dock_id in ("inspector", "log"):
        dock = window.dock_for(dock_id)
        if is_visible_region(dock):
            candidates.append(dock)
    return candidates


def _active_page(window) -> QWidget | None:
    grid = getattr(window, "editor_grid", None)
    if grid is None:
        return None
    area = grid.active_area
    current = area.currentWidget() if hasattr(area, "currentWidget") else None
    return current if current is not None else None


def _region_of(window, widget: QWidget | None) -> QWidget | None:
    """The candidate that contains ``widget``, or ``None``."""
    current = widget
    while current is not None:
        if current in focus_candidates(window):
            return current
        current = current.parentWidget()
    return None


def focus_next(window, *, reverse: bool = False) -> QWidget | None:
    """Move focus to the next (or previous) visible region; returns it."""
    candidates = focus_candidates(window)
    if not candidates:
        return None
    current = _region_of(window, QApplication.focusWidget())
    # No region holds focus yet: forward starts at the first, reverse at the last.
    start = -1 if not reverse else len(candidates)
    index = start if current is None else candidates.index(current)
    step = -1 if reverse else 1
    target = candidates[(index + step) % len(candidates)]
    target.setFocus()
    return target


__all__ = ["REGIONS", "focus_candidates", "focus_next", "is_visible_region"]
