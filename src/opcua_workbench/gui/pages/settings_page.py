"""Settings page: the machine-local facts this build actually uses.

Phase 3 replaces the read-only view with the searchable Basic/Advanced editor.
Until then it must not show editable controls that do nothing.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QLabel, QVBoxLayout, QWidget

from ... import __version__
from ...config import AppSettings, config_dir
from ...layouts import LayoutStore
from ..session_manager import SessionManager
from ..tab_notice import TabNotice

SUMMARY = "Machine-local settings and file locations. Projects stay portable; layouts never leave this machine."
DETAIL = (
    "Settings and named layouts are stored in the per-user configuration directory. A project file "
    "records endpoints and start nodes only — no credentials, no geometry."
)


class SettingsPage(QWidget):
    """Read-only settings overview."""

    def __init__(
        self,
        settings: AppSettings,
        manager: SessionManager,
        layouts: LayoutStore,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._manager = manager
        self._layouts = layouts

        notice = TabNotice(SUMMARY, DETAIL, self)
        self.form = QFormLayout()
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.version_value = QLabel(self)
        self.config_value = QLabel(self)
        self.layouts_value = QLabel(self)
        self.trust_value = QLabel(self)
        self.theme_value = QLabel(self)
        self.log_value = QLabel(self)
        self.recent_value = QLabel(self)
        for value in (
            self.version_value,
            self.config_value,
            self.layouts_value,
            self.trust_value,
            self.theme_value,
            self.log_value,
            self.recent_value,
        ):
            value.setObjectName("mutedLabel")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setWordWrap(True)

        self.form.addRow("Application version", self.version_value)
        self.form.addRow("Configuration directory", self.config_value)
        self.form.addRow("Layouts file", self.layouts_value)
        self.form.addRow("Trust store", self.trust_value)
        self.form.addRow("Theme", self.theme_value)
        self.form.addRow("Log level", self.log_value)
        self.form.addRow("Recent endpoints", self.recent_value)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addLayout(self.form)
        layout.addStretch(1)
        self.refresh()

    def refresh(self) -> None:
        self.version_value.setText(__version__)
        self.config_value.setText(str(config_dir()))
        self.layouts_value.setText(str(self._layouts.path))
        self.trust_value.setText(self._manager.trust_store.summary())
        self.theme_value.setText(self._settings.theme)
        self.log_value.setText(self._settings.log_level)
        self.recent_value.setText(
            "\n".join(self._settings.recent_endpoints) if self._settings.recent_endpoints else "(none yet)"
        )
