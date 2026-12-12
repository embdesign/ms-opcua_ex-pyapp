"""Honesty helpers: a one-line page notice and a collapsed options row.

An ``OptionsRow`` names every non-default value it is hiding in its toggle text,
so a collapsed row can never shape a request silently.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget


class TabNotice(QLabel):
    """One-line description of a page; the full text is its tooltip."""

    def __init__(self, summary: str, detail: str = "", parent: QWidget | None = None) -> None:
        super().__init__(summary, parent)
        self._summary = summary
        self._detail = detail or summary
        self.setObjectName("mutedLabel")
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setWordWrap(False)
        self.setToolTip(self._detail)

    def set_verbose(self, verbose: bool) -> None:
        self.setText(self._detail if verbose else self._summary)
        self.setWordWrap(bool(verbose))


class OptionsRow(QWidget):
    """A toggle that reveals advanced controls and names their non-default state."""

    def __init__(self, title: str = "Options", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._title = title
        self._summary = ""
        self.toggle = QToolButton(self)
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.toggled.connect(self._on_toggled)
        self._body = QWidget(self)
        self._body_layout = QHBoxLayout(self._body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body.setVisible(False)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)
        toggle_row = QHBoxLayout()
        toggle_row.setContentsMargins(0, 0, 0, 0)
        toggle_row.addWidget(self.toggle)
        toggle_row.addStretch(1)
        outer.addLayout(toggle_row)
        outer.addWidget(self._body)
        self._refresh_text()

    def add(self, widget: QWidget) -> None:
        self._body_layout.addWidget(widget)

    def add_stretch(self) -> None:
        self._body_layout.addStretch(1)

    def set_active(self, summary: str) -> None:
        """Name the non-default values currently hidden, or ``""`` for defaults."""
        self._summary = " ".join(str(summary or "").split())
        self._refresh_text()

    def active_summary(self) -> str:
        return self._summary

    def _refresh_text(self) -> None:
        arrow = "▾" if self.toggle.isChecked() else "▸"
        suffix = f" ({self._summary})" if self._summary else ""
        self.toggle.setText(f"{self._title}{suffix} {arrow}")

    def _on_toggled(self, checked: bool) -> None:
        self._body.setVisible(checked)
        self._refresh_text()
