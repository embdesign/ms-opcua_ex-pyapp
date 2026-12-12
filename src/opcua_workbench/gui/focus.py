"""Focus memory: returning to a page returns the caret to where it was.

The workbench switches pages constantly (Ctrl+PgUp/PgDn, the activity bar, a
project load, a layout restore). Qt does not remember which control had focus
inside a ``QStackedWidget`` page, so an operator who leaves the Connection
page mid-form and comes back lands on whatever the tab order starts with.
:class:`FocusMemory` closes that gap: the page records the focused widget when
it is left and restores it when it is shown again, falling back to the page's
first focusable control when nothing was remembered — or when the remembered
widget no longer exists.

This module is GUI-only and holds no session state: focusing a widget sends
nothing to any server, and a remembered widget is only ever *focused*, never
clicked or edited.
"""

from __future__ import annotations

import logging
from typing import Any

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

_logger = logging.getLogger(__name__)

def is_alive(widget: Any) -> bool:
    """Whether a Qt widget still exists on the C++ side (not deleted by Qt)."""
    return widget is not None and shiboken6.isValid(widget)


def is_focusable(widget: Any) -> bool:
    """Whether the keyboard can land on this widget right now.

    Every Qt focus policy except ``NoFocus`` receives Tab focus (Tab, Click,
    Strong and Wheel all include it), so only ``NoFocus`` disqualifies.
    """
    if not isinstance(widget, QWidget) or not is_alive(widget):
        return False
    if widget.focusPolicy() == Qt.FocusPolicy.NoFocus:
        return False
    return bool(widget.isEnabled())


def first_focusable(root: QWidget) -> QWidget | None:
    """The first keyboard-reachable descendant of ``root`` (or ``root`` itself).

    Used as the fallback when a page has no remembered focus: the widget Qt's
    own tab order would start from, found without touching the tab-order API.
    Children are scanned in creation order, which is the layout order the
    pages build in.
    """
    if not is_alive(root):
        return None
    if is_focusable(root):
        return root
    for child in root.findChildren(QWidget):
        if is_focusable(child) and child.isVisibleTo(root):
            return child
    return None


class FocusMemory:
    """Per-group (per-page) memory of the last focused widget.

    ``note`` is called with the page id that is about to be hidden and the
    focus widget the container still holds; ``restore`` is called after the new
    page became visible. A remembered widget that was deleted, disabled or is
    not part of the page any more is dropped honestly — the fallback then
    focuses the page's first focusable control instead.
    """

    def __init__(self) -> None:
        self._last: dict[str, QWidget] = {}

    def note(self, group: str, widget: QWidget | None) -> None:
        """Record that ``widget`` had the keyboard on ``group``.

        A focus-less switch (``widget`` is None or not focusable) keeps the
        previous memory: losing the caret is not a reason to forget it.
        """
        if not group:
            return
        if is_focusable(widget):
            self._last[group] = widget

    def restore(self, group: str, page: QWidget) -> bool:
        """Focus the remembered widget of ``group``, else the page's first focusable.

        Returns whether the keyboard landed somewhere on the page.
        """
        if not is_alive(page):
            return False
        remembered = self._last.get(group)
        if remembered is not None and not is_alive(remembered):
            # The widget is gone (the page rebuilt it); forget rather than lie.
            self._last.pop(group, None)
            remembered = None
        if (
            remembered is not None
            and remembered is not page
            and page.isAncestorOf(remembered)
            and is_focusable(remembered)
            and remembered.isVisibleTo(page)
        ):
            remembered.setFocus(Qt.FocusReason.OtherFocusReason)
            return True
        fallback = first_focusable(page)
        if fallback is not None:
            fallback.setFocus(Qt.FocusReason.OtherFocusReason)
            return True
        return False

    def forget(self, group: str) -> None:
        """Drop one group's memory (used when a page or session goes away)."""
        self._last.pop(group, None)

    def clear(self) -> None:
        self._last.clear()
