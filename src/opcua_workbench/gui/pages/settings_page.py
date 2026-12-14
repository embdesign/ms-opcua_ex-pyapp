"""Settings page: the machine-local facts this build uses, and the searchable editor.

The editor renders ``settings_registry``: every persisted field is described once
there, and a key that is not described cannot be edited. A managed field (recent
endpoints, profiles, the last activity/layout/project) is shown read-only because
only the code that owns it may change it. A rejected value names itself and
nothing is written.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ... import __version__, settings_registry
from ...config import AppSettings, config_dir
from ...errors import ConfigurationError
from ...layouts import LayoutStore
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from ..theme import apply_theme

SUMMARY = "Searchable machine-local settings. Projects stay portable; layouts never leave this machine."
DETAIL = (
    "Every setting is described once in settings_registry and edited here. A managed value (recent "
    "endpoints, profiles, last activity/layout/project) is read-only because the code that owns it "
    "changes it. A rejected value names itself and nothing is written. Settings live in the "
    "per-user configuration directory; a project file never carries them."
)


class SettingsPage(QWidget):
    """Read-only machine facts plus the registry-driven editor."""

    status_changed = Signal(str)
    setting_applied = Signal(str)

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
        self._specs: tuple[settings_registry.SettingSpec, ...] = ()

        notice = TabNotice(SUMMARY, DETAIL, self)

        # -- machine facts (read-only) -----------------------------------
        facts = QFormLayout()
        facts.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.version_value = QLabel(self)
        self.config_value = QLabel(self)
        self.layouts_value = QLabel(self)
        self.trust_value = QLabel(self)
        for value in (self.version_value, self.config_value, self.layouts_value, self.trust_value):
            value.setObjectName("mutedLabel")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setWordWrap(True)
        facts.addRow("Application version", self.version_value)
        facts.addRow("Configuration directory", self.config_value)
        facts.addRow("Layouts file", self.layouts_value)
        facts.addRow("Trust store", self.trust_value)

        # -- editor -------------------------------------------------------
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Search settings by name or description…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._refresh_list)
        self.advanced_check = QCheckBox("Show advanced", self)
        self.advanced_check.toggled.connect(self._refresh_list)

        search_row = QHBoxLayout()
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(self.advanced_check)

        self.list = QListWidget(self)
        self.list.setObjectName("settingsList")
        self.list.setAlternatingRowColors(True)
        self.list.currentRowChanged.connect(self._on_selection_changed)

        self.description_label = QLabel("", self)
        self.description_label.setObjectName("mutedLabel")
        self.description_label.setWordWrap(True)

        self.text_edit = QLineEdit(self)
        self.choice_combo = QComboBox(self)
        self.bool_check = QCheckBox(self)
        self.managed_value = QLabel("", self)
        self.managed_value.setObjectName("mutedLabel")
        self.managed_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.managed_value.setWordWrap(True)
        for widget in (self.text_edit, self.choice_combo, self.bool_check, self.managed_value):
            widget.hide()

        value_form = QFormLayout()
        value_form.addRow("Value", self.text_edit)
        value_form.addRow("", self.choice_combo)
        value_form.addRow("", self.bool_check)
        value_form.addRow("", self.managed_value)

        self.apply_button = QPushButton("Apply", self)
        self.apply_button.clicked.connect(self.apply)
        self.apply_button.setEnabled(False)
        self.problem_label = QLabel("", self)
        self.problem_label.setObjectName("mutedLabel")
        self.problem_label.setWordWrap(True)

        apply_row = QHBoxLayout()
        apply_row.addWidget(self.apply_button)
        apply_row.addWidget(self.problem_label, 1)

        self.status_label = QLabel("Pick a setting to edit it. Managed values are read-only.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(notice)
        layout.addWidget(QLabel("This installation", self))
        layout.addLayout(facts)
        layout.addSpacing(8)
        layout.addWidget(QLabel("Settings", self))
        layout.addLayout(search_row)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.description_label)
        layout.addLayout(value_form)
        layout.addLayout(apply_row)
        layout.addWidget(self.status_label)

        self.refresh()

    # -- facts ------------------------------------------------------------
    def visible_keys(self) -> list[str]:
        return [spec.key for spec in self._specs]

    def selected_key(self) -> str:
        row = self.list.currentRow()
        return self._specs[row].key if 0 <= row < len(self._specs) else ""

    # -- list -------------------------------------------------------------
    def refresh(self) -> None:
        self.version_value.setText(__version__)
        self.config_value.setText(str(config_dir()))
        self.layouts_value.setText(str(self._layouts.path))
        self.trust_value.setText(self._manager.trust_store.summary())
        self._refresh_list()

    def _refresh_list(self) -> None:
        previous = self.selected_key()
        self._specs = settings_registry.search(
            self.search_edit.text(), include_advanced=self.advanced_check.isChecked()
        )
        self.list.blockSignals(True)
        self.list.clear()
        for spec in self._specs:
            label = spec.title if not spec.advanced else f"{spec.title} (advanced)"
            item = QListWidgetItem(label, self.list)
            item.setData(Qt.ItemDataRole.UserRole, spec.key)
            item.setToolTip(f"{spec.key} — {spec.description}")
        self.list.blockSignals(False)
        keys = self.visible_keys()
        self.list.setCurrentRow(keys.index(previous) if previous in keys else (0 if keys else -1))
        self._on_selection_changed(self.list.currentRow())

    def _on_selection_changed(self, row: int) -> None:
        if not (0 <= row < len(self._specs)):
            for widget in (self.text_edit, self.choice_combo, self.bool_check, self.managed_value):
                widget.hide()
            self.description_label.clear()
            self.apply_button.setEnabled(False)
            return
        spec = self._specs[row]
        self.description_label.setText(f"{spec.key} — {spec.description}")
        for widget in (self.text_edit, self.choice_combo, self.bool_check, self.managed_value):
            widget.hide()
        value = settings_registry.current_value(self._settings, spec.key)
        if spec.kind in (settings_registry.TEXT, settings_registry.NUMBER):
            self.text_edit.setText("" if value is None else str(value))
            self.text_edit.show()
        elif spec.kind == settings_registry.CHOICE:
            self.choice_combo.clear()
            self.choice_combo.addItems(spec.choices)
            index = self.choice_combo.findText(str(value))
            self.choice_combo.setCurrentIndex(index if index >= 0 else 0)
            self.choice_combo.show()
        elif spec.kind == settings_registry.BOOLEAN:
            self.bool_check.setChecked(bool(value))
            self.bool_check.show()
        else:
            self.managed_value.setText(settings_registry.value_text(self._settings, spec.key))
            self.managed_value.show()
        self.apply_button.setEnabled(spec.editable())
        self.problem_label.clear()

    # -- apply ------------------------------------------------------------
    def _pending_value(self) -> object:
        spec = self._specs[self.list.currentRow()]
        if spec.kind == settings_registry.BOOLEAN:
            return self.bool_check.isChecked()
        if spec.kind == settings_registry.CHOICE:
            return self.choice_combo.currentText()
        return self.text_edit.text()

    def apply(self) -> bool:
        row = self.list.currentRow()
        if not (0 <= row < len(self._specs)):
            return False
        spec = self._specs[row]
        problem = settings_registry.apply_value(self._settings, spec.key, self._pending_value())
        if problem is not None:
            self.problem_label.setText(problem)
            self._set_status(problem)
            return False
        self.problem_label.clear()
        try:
            self._settings.save()
        except (ConfigurationError, OSError) as exc:
            self._set_status(f"Saved in memory but not written: {exc}")
            return False
        if spec.key == "theme":
            app = QApplication.instance()
            if app is not None:
                apply_theme(app, self._settings.theme)
            self.setting_applied.emit(spec.key)
            self._set_status(f"{spec.title} applied now and saved.")
            return True
        self.setting_applied.emit(spec.key)
        self._set_status(
            f"{spec.title} saved. Settings other than the theme are read when they are next used."
        )
        return True

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        """No owned resources; the settings object belongs to the window."""


__all__ = ["SettingsPage"]

