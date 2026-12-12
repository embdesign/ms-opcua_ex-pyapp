"""The settings editor: a searchable form rendered from the settings registry.

The dialog renders :data:`opcua_workbench.settings_registry.SETTINGS` — one row
per persisted setting, grouped Basic/Advanced, each with its title, description
and validated editor. It never invents a key: a setting exists here only because
the registry declares it (a drift test pins that). Managed settings
(``recent_endpoints``, ``profiles``) appear as read-only rows that name their
owner instead of an editable field an operator could corrupt.

Applying writes through the caller's :class:`~opcua_workbench.config.AppSettings`
and saves it; a rejected value is named in the status line and nothing is
written, so a half-applied settings change cannot happen. Opening or closing the
dialog performs no device activity.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..config import AppSettings
from ..settings_registry import (
    CATEGORIES,
    KIND_BOOL,
    KIND_CHOICE,
    KIND_FLOAT,
    KIND_INT,
    SettingSpec,
    coerce_text,
    specs,
    validate,
)

_logger = logging.getLogger(__name__)


class _SettingRow:
    """One editor bound to one spec, with its validation."""

    def __init__(self, spec: SettingSpec, value: Any) -> None:
        self.spec = spec
        self.caption: QLabel | None = None
        self.container: QWidget | None = None
        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        self.error_label.hide()

        if not spec.editable:
            self.widget: QWidget | None = None
            shown = value if value not in (None, (), []) else "none yet"
            if isinstance(value, (list, tuple)):
                shown = f"{len(value)} entr{'y' if len(value) == 1 else 'ies'}"
            self.value_label = QLabel(str(shown))
            self.value_label.setObjectName("hintLabel")
            self.value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            return

        self.value_label = None
        if spec.kind == KIND_BOOL:
            box = QCheckBox()
            box.setChecked(bool(value))
            self.widget = box
        elif spec.kind == KIND_CHOICE:
            combo = QComboBox()
            combo.addItems(list(spec.choices))
            index = combo.findText(str(value))
            combo.setCurrentIndex(index if index >= 0 else 0)
            self.widget = combo
        elif spec.kind == KIND_INT:
            spin = QSpinBox()
            spin.setRange(
                int(spec.minimum) if spec.minimum is not None else -2_147_483_640,
                int(spec.maximum) if spec.maximum is not None else 2_147_483_640,
            )
            if isinstance(value, int):
                spin.setValue(value)
            self.widget = spin
        elif spec.kind == KIND_FLOAT:
            spin = QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setRange(
                float(spec.minimum) if spec.minimum is not None else -1_000_000_000.0,
                float(spec.maximum) if spec.maximum is not None else 1_000_000_000.0,
            )
            if isinstance(value, (int, float)):
                spin.setValue(float(value))
            self.widget = spin
        else:  # KIND_TEXT
            edit = QLineEdit("" if value is None else str(value))
            self.widget = edit

    # -- read / write --------------------------------------------------------
    def current_value(self) -> tuple[Any, str | None]:
        spec = self.spec
        if self.widget is None:
            return None, None  # managed: never written from here
        if spec.kind == KIND_BOOL:
            assert isinstance(self.widget, QCheckBox)
            return self.widget.isChecked(), None
        if spec.kind == KIND_CHOICE:
            assert isinstance(self.widget, QComboBox)
            return self.widget.currentText(), None
        if spec.kind == KIND_INT:
            assert isinstance(self.widget, QSpinBox)
            return self.widget.value(), None
        if spec.kind == KIND_FLOAT:
            assert isinstance(self.widget, QDoubleSpinBox)
            return self.widget.value(), None
        assert isinstance(self.widget, QLineEdit)
        value, error = coerce_text(spec, self.widget.text())
        if error:
            return None, error
        return value, validate(spec, value)

    def show_error(self, message: str | None) -> None:
        if message:
            self.error_label.setText(f"{self.spec.title}: {message}")
            self.error_label.show()
        else:
            self.error_label.clear()
            self.error_label.hide()


class SettingsDialog(QDialog):
    """Searchable, validated editor over the settings registry."""

    #: Emitted after a successful Apply/OK, with the keys that changed. The
    #: window reacts (theme, descriptions) and persists nothing itself.
    settings_applied = Signal(list)

    def __init__(self, settings: AppSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._rows: dict[str, _SettingRow] = {}
        self._group_rows: dict[str, list[str]] = {category: [] for category in CATEGORIES}

        self.setWindowTitle("Settings")
        self.setModal(True)
        self.resize(640, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        header = QLabel(
            "Every setting lives once in the settings registry; this form renders it. "
            "Nothing here connects, subscribes or sends."
        )
        header.setObjectName("hintLabel")
        header.setWordWrap(True)
        root.addWidget(header)

        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Filter settings\u2026")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._refilter)
        root.addWidget(self.search_edit)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(10)
        self._groups: dict[str, QGroupBox] = {}
        for category in CATEGORIES:
            group = QGroupBox(category, body)
            form = QFormLayout(group)
            form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for spec in specs(category):
                self._add_row(form, group, spec)
            body_layout.addWidget(group)
            self._groups[category] = group
        body_layout.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("hintLabel")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Apply, Qt.Horizontal, self
        )
        buttons.button(QDialogButtonBox.Apply).setText("Apply")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.Apply).clicked.connect(lambda _checked=False: self._apply())
        root.addWidget(buttons)

    # -- construction --------------------------------------------------------
    def _add_row(self, form: QFormLayout, group: QGroupBox, spec: SettingSpec) -> None:
        value = getattr(self._settings, spec.key, spec.display_default())
        row = _SettingRow(spec, value)
        self._rows[spec.key] = row
        self._group_rows[spec.category].append(spec.key)

        caption = QLabel(spec.title)
        caption.setToolTip(f"{spec.description}\n\nKey: {spec.key}")
        row.caption = caption
        field = QWidget(group)
        row.container = field
        field_layout = QVBoxLayout(field)
        field_layout.setContentsMargins(0, 0, 0, 0)
        field_layout.setSpacing(2)
        if row.widget is not None:
            field_layout.addWidget(row.widget)
        if row.value_label is not None:
            field_layout.addWidget(row.value_label)
        note = spec.description
        if spec.restart_required:
            note = f"{note} (takes effect on the next start)"
        if spec.read_only:
            note = f"{note} — read-only here"
        hint = QLabel(note)
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        field_layout.addWidget(hint)
        field_layout.addWidget(row.error_label)
        form.addRow(caption, field)

    # -- filtering -----------------------------------------------------------
    def _refilter(self, text: str) -> None:
        words = [word.lower() for word in (text or "").split() if word.strip()]
        for category, keys in self._group_rows.items():
            visible_in_group = 0
            for key in keys:
                row = self._rows[key]
                haystack = f"{row.spec.title} {row.spec.description} {row.spec.key}".lower()
                matches = not words or all(word in haystack for word in words)
                self._set_row_visible(row, matches)
                if matches:
                    visible_in_group += 1
            self._groups[category].setVisible(visible_in_group > 0)

    def _set_row_visible(self, row: _SettingRow, visible: bool) -> None:
        if row.caption is not None:
            row.caption.setVisible(visible)
        if row.container is not None:
            row.container.setVisible(visible)

    # -- apply ---------------------------------------------------------------
    def _apply(self) -> bool:
        values: dict[str, Any] = {}
        problems: list[str] = []
        for key, row in self._rows.items():
            if not row.spec.editable:
                continue
            value, error = row.current_value()
            row.show_error(error)
            if error:
                problems.append(f"{row.spec.title}: {error}")
                continue
            values[key] = value
        if problems:
            self.status_label.setText("Not saved — " + "; ".join(problems))
            _logger.warning("Settings rejected: %s", "; ".join(problems))
            return False

        changed = [key for key, value in values.items() if getattr(self._settings, key, None) != value]
        for key, value in values.items():
            setattr(self._settings, key, value)
        if changed:
            self._settings.save()
            self.status_label.setText(f"Saved {len(changed)} setting(s).")
            self.settings_applied.emit(changed)
            _logger.info("Saved settings: %s", ", ".join(sorted(changed)))
        else:
            self.status_label.setText("No setting changed.")
        return True

    def _on_accept(self) -> None:
        if self._apply():
            self.accept()
