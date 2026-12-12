"""Honest placeholder for an activity whose phase has not landed."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ...operator_text import not_built_notice
from ..activity import ActivitySpec
from ..tab_notice import TabNotice


class NotBuiltPage(QWidget):
    """States what is missing instead of showing inert controls."""

    def __init__(self, spec: ActivitySpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        text = not_built_notice(spec.title, spec.phase)
        notice = TabNotice(text, text, self)
        title = QLabel(f"{spec.title} · {spec.phase}", self)
        title.setObjectName("accentLabel")
        body = QLabel(text, self)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addSpacing(8)
        layout.addWidget(title)
        layout.addWidget(body)
        layout.addStretch(1)
