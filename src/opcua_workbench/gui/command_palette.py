"""The command palette: every command of the registry, filtered by typing.

The palette owns no behaviour of its own — it lists ``CommandRegistry`` entries and
emits the chosen id; the window routes that id to the same handler the menu action
uses.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..shortcuts import CommandRegistry, CommandSpec


class CommandPalette(QDialog):
    """A modal filter over the command registry."""

    command_chosen = Signal(str)

    def __init__(self, registry: CommandRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._registry = registry
        self._specs: tuple[CommandSpec, ...] = ()
        self.setWindowTitle("Command palette")
        self.setModal(True)
        self.resize(520, 360)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Type a command name…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._refresh)
        self.filter_edit.returnPressed.connect(self.accept)

        self.list = QListWidget(self)
        self.list.setObjectName("commandPaletteList")
        self.list.setAlternatingRowColors(True)
        self.list.itemActivated.connect(self._on_item_activated)

        self.hint_label = QLabel("Enter runs the highlighted command; Esc closes.", self)
        self.hint_label.setObjectName("mutedLabel")
        self.hint_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(self.filter_edit)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.hint_label)

        self._refresh(self.filter_edit.text())

    # -- facts ------------------------------------------------------------
    def visible_ids(self) -> list[str]:
        return [spec.id for spec in self._specs]

    def selected_id(self) -> str:
        row = self.list.currentRow()
        return self._specs[row].id if 0 <= row < len(self._specs) else ""

    # -- behaviour --------------------------------------------------------
    def _refresh(self, text: str) -> None:
        previous = self.selected_id()
        self._specs = self._registry.search(text)
        self.list.clear()
        for spec in self._specs:
            label = f"{spec.title}    {spec.key}" if spec.key else spec.title
            item = QListWidgetItem(label, self.list)
            item.setData(Qt.ItemDataRole.UserRole, spec.id)
            item.setToolTip(f"{spec.id} — {spec.category}")
        ids = self.visible_ids()
        if previous in ids:
            self.list.setCurrentRow(ids.index(previous))
        elif ids:
            self.list.setCurrentRow(0)
        self.list.setEnabled(bool(ids))
        self.hint_label.setText(
            "Enter runs the highlighted command; Esc closes."
            if ids
            else "No command matches that text."
        )

    def _on_item_activated(self, _item: QListWidgetItem) -> None:
        self.accept()

    def accept(self) -> None:
        command_id = self.selected_id()
        if command_id:
            self.command_chosen.emit(command_id)
        super().accept()


__all__ = ["CommandPalette"]
