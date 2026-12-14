"""A wrapping flow layout for dense control rows.

The workbench packs many small controls (a label, a field, a few buttons) onto
one horizontal row. When an editor pane is narrowed — by resizing the window or
by splitting two sessions side by side — a plain ``QHBoxLayout`` squeezes every
widget below the width its text needs, so labels and buttons truncate. That is
the "squashed when I resize" symptom.

:class:`FlowLayout` lays items left to right and **wraps to a new line** when
the next item no longer fits, so each control keeps the width it asks for and
the row grows taller instead of clipping. It implements the slice of the
``QHBoxLayout`` API the pages use (``addWidget`` with an optional stretch,
``addSpacing``, ``addStretch``, ``addLayout``), so a row switches layout
without touching its contents.

The wrapping algorithm is the canonical Qt "Flow Layout" example, ported to
PySide6 and extended with a second pass that hands a line's leftover width to
its expanding items (a stretched field still fills the line, as it did under
``QHBoxLayout``). ``addWidget``/``addLayout`` are inherited from
:class:`QLayout`, which wraps each argument in a ``QLayoutItem`` and routes it
through :meth:`addItem` — the single insertion hook this class overrides.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QSizePolicy, QSpacerItem

__all__ = ["FlowLayout"]


class FlowLayout(QLayout):
    """A ``QLayout`` that arranges items in rows and wraps when full.

    ``margin``/``spacing`` follow the widget style when left as ``-1``. Items
    always start each line at the left edge, so a row stays left-aligned
    without a trailing :meth:`addStretch` (one is harmless: an expanding
    spacer has a zero size hint and simply absorbs the line's leftover width).
    """

    def __init__(self, parent=None, margin: int = -1, spacing: int = -1) -> None:
        super().__init__(parent)
        if parent is not None:
            self.setContentsMargins(margin, margin, margin, margin)
        self._items: list = []
        self._stretch: dict[int, int] = {}
        if spacing >= 0:
            self.setSpacing(spacing)

    # -- item storage (the only insertion hook QLayout needs) --------------
    def addItem(self, item) -> None:  # noqa: N802 - Qt naming
        self._items.append(item)

    def addWidget(self, widget, stretch: int = 0, alignment=None) -> None:  # noqa: N802
        # QLayout.addWidget wraps the widget and routes it through addItem; the
        # stretch is remembered so the second layout pass can honour it.
        super().addWidget(widget)
        if stretch:
            self._stretch[id(self._items[-1])] = stretch

    def addLayout(self, layout, stretch: int = 0) -> None:  # noqa: N802
        super().addLayout(layout)
        if stretch:
            self._stretch[id(self._items[-1])] = stretch

    def addSpacing(self, size: int) -> None:  # noqa: N802 - Qt naming
        if size > 0:
            self.addItem(QSpacerItem(size, 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum))

    def addStretch(self, stretch: int = 0) -> None:  # noqa: N802 - Qt naming
        policy = QSizePolicy.Policy.Expanding if stretch >= 0 else QSizePolicy.Policy.Minimum
        self.addItem(QSpacerItem(0, 0, policy, QSizePolicy.Policy.Minimum))

    def count(self) -> int:  # noqa: N802 - Qt naming
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802 - Qt naming
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):  # noqa: N802 - Qt naming
        if 0 <= index < len(self._items):
            item = self._items.pop(index)
            self._stretch.pop(id(item), None)
            return item
        return None

    # -- expansion / height-for-width --------------------------------------
    def expandingDirections(self):  # noqa: N802 - Qt naming
        # The row never asks for more width than its items need; the parent
        # decides the width and we wrap to fit it.
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802 - Qt naming
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - Qt naming
        return self._height(self._lines(width))

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt naming
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802 - Qt naming
        # The narrowest honest width is the widest single item: at that width
        # every item sits on its own line.
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        left, top, right, bottom = self.getContentsMargins()
        size += QSize(left + right, top + bottom)
        return size

    # -- geometry ----------------------------------------------------------
    def setGeometry(self, rect: QRect) -> None:  # noqa: N802 - Qt naming
        super().setGeometry(rect)
        left, top, right, bottom = self.getContentsMargins()
        effective = rect.adjusted(left, top, -right, -bottom)
        space_x, space_y = self._spacing()
        y = effective.y()
        for line in self._lines(effective.width()):
            self._place_line(line, effective, y, space_x)
            y += max(item.sizeHint().height() for item in line) + space_y

    # -- internals ---------------------------------------------------------
    def _spacing(self) -> tuple[int, int]:
        space = self.spacing()
        if space < 0:
            space = 6
        return space, space

    def _expandable(self, item) -> bool:
        if self._stretch.get(id(item)):
            return True
        widget = item.widget()
        if widget is None:
            return False
        return widget.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding

    def _lines(self, width: int) -> list[list]:
        """Group the items into lines that fit ``width`` (wrapping by size hint)."""
        space_x, _ = self._spacing()
        lines: list[list] = []
        current: list = []
        x = 0
        for item in self._items:
            hint = item.sizeHint().width()
            gap = space_x if current else 0
            if current and x + gap + hint > width + 1:
                lines.append(current)
                current = []
                x = 0
                gap = 0
            current.append(item)
            x += gap + hint
        if current:
            lines.append(current)
        return lines

    def _height(self, lines: list[list]) -> int:
        if not lines:
            return 0
        _, space_y = self._spacing()
        left, top, right, bottom = self.getContentsMargins()
        height = sum(max(item.sizeHint().height() for item in line) for line in lines)
        height += space_y * (len(lines) - 1)
        return height + top + bottom

    def _place_line(self, line: list, effective: QRect, y: int, space_x: int) -> None:
        hints = [item.sizeHint() for item in line]
        total = sum(h.width() for h in hints) + space_x * (len(line) - 1)
        leftover = effective.right() + 1 - effective.x() - total
        expandable = [i for i, item in enumerate(line) if self._expandable(item)]
        extra = [0] * len(line)
        if leftover > 0 and expandable:
            share = leftover // len(expandable)
            remainder = leftover - share * len(expandable)
            for position, index in enumerate(expandable):
                extra[index] = share + (1 if position < remainder else 0)
        x = effective.x()
        for index, item in enumerate(line):
            width = hints[index].width() + extra[index]
            item.setGeometry(QRect(QPoint(x, y), QSize(width, hints[index].height())))
            x += width + space_x
