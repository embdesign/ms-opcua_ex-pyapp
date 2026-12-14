"""A label that keeps its full text but paints an elided version when narrow.

Status lines and section headers carry sentences longer than a narrow editor
pane. A plain ``QLabel`` clips them mid-word with no ellipsis, so the operator
sees ``"Layout 'Default' applied: 2 pane"`` and cannot recover the rest. That is
the "squashed when I resize" symptom on the text side.

:class:`ElidedLabel` stores the **full** text — ``text()`` always returns it, so
tests, logging and screen readers read the whole sentence — and, when the widget
is too narrow to show it on one line, *displays* it elided with an ellipsis and
puts the full text in the tooltip. Nothing is silently lost: the sentence is
either fully visible or fully available on hover.

This is deliberately not ``wordWrap``: a status bar or a one-line header must
not grow taller when the window narrows.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

__all__ = ["ElidedLabel"]


class ElidedLabel(QLabel):
    """A single-line label that elides (never clips) and keeps its full text.

    ``text()`` returns the full string; the widget paints an elided copy when
    the width is too small. The tooltip tracks the full text so the elided tail
    is always recoverable, unless a caller sets its own richer tooltip.
    """

    #: Marks the widget for the layout probe: it shows elided text honestly.
    elides_text = True

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._full_text = text or ""
        self._auto_tooltip = True
        if self._full_text:
            super().setToolTip(self._full_text)

    # -- text --------------------------------------------------------------
    def setText(self, text: str) -> None:  # noqa: N802 - Qt naming
        self._full_text = text or ""
        if self._auto_tooltip:
            super().setToolTip(self._full_text)
        self._refresh_display()

    def text(self) -> str:  # noqa: D401 - the full, un-elided text
        return self._full_text

    def setToolTip(self, text: str) -> None:  # noqa: N802 - Qt naming
        # An explicit tooltip (richer than the plain text) wins and survives a
        # later resize; the auto-sync only runs while no custom tooltip is set.
        self._auto_tooltip = not text or text == self._full_text
        super().setToolTip(text)

    # -- painting ----------------------------------------------------------
    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().resizeEvent(event)
        self._refresh_display()

    def _refresh_display(self) -> None:
        available = self.contentsRect().width()
        elided = self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, max(0, available)
        )
        if elided != super().text():
            super().setText(elided)

    def sizeHint(self):  # noqa: N802 - Qt naming
        # Ask for the full text so a wide pane shows it whole. The displayed
        # (elided) copy must not shrink the hint, or a narrow pane would never
        # be offered the room to show more.
        hint = super().sizeHint()
        if self._full_text:
            hint.setWidth(self.fontMetrics().horizontalAdvance(self._full_text) + 4)
        return hint

    def minimumSizeHint(self):  # noqa: N802 - Qt naming
        # Let the layout shrink this label: it elides instead of forcing the
        # row wider, which is what keeps a narrow pane from clipping the tail.
        hint = super().minimumSizeHint()
        hint.setWidth(self.fontMetrics().horizontalAdvance("…") + 8)
        return hint
