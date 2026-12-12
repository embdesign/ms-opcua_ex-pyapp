"""The command palette: one searchable entry point for every registered command.

The palette is a thin view over :class:`opcua_workbench.shortcuts.CommandRegistry`:
it filters with the registry, shows each command's category and shortcut, and
triggers through the registry — it never calls a window method directly and
never defines a key binding of its own. That is what keeps the menus, the
palette and the conflict report describing the same set of commands.

Opening the palette performs no device activity; triggering a command runs
exactly the handler the window bound for it.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..shortcuts import Command, CommandRegistry

_logger = logging.getLogger(__name__)

_COMMAND_ROLE = Qt.UserRole + 21


class CommandPalette(QDialog):
    """Searchable list of the window's commands (Ctrl+Shift+P)."""

    #: Emitted with the command id after the operator picked one. The window
    #: triggers it through the registry; the palette never runs handlers.
    command_requested = Signal(str)

    def __init__(self, registry: CommandRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._registry = registry
        self.setWindowTitle("Commands")
        self.setModal(True)
        self.resize(560, 380)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Type to find a command\u2026")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._refilter)
        self.search_edit.installEventFilter(self)
        layout.addWidget(self.search_edit)

        self.list_widget = QListWidget(self)
        self.list_widget.setUniformItemSizes(True)
        self.list_widget.itemActivated.connect(lambda _item: self._accept_selection())
        self.list_widget.itemClicked.connect(lambda _item: self._accept_selection())
        layout.addWidget(self.list_widget, 1)

        self.hint_label = QLabel("Enter runs the highlighted command. Esc closes.")
        self.hint_label.setObjectName("hintLabel")
        layout.addWidget(self.hint_label)

        self._refilter("")
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    # -- filtering -----------------------------------------------------------
    def _refilter(self, text: str) -> None:
        self.list_widget.clear()
        for command in self._registry.find(text):
            if not command.enabled:
                continue
            item = QListWidgetItem(self._label_for(command), self.list_widget)
            item.setData(_COMMAND_ROLE, command.spec.command_id)
            item.setToolTip(command.spec.description or command.spec.title)
        if self.list_widget.count() and self.list_widget.currentRow() < 0:
            self.list_widget.setCurrentRow(0)

    def _label_for(self, command: Command) -> str:
        shortcut = command.spec.shortcut
        if shortcut:
            shortcut = QKeySequence(shortcut).toString(QKeySequence.NativeText)
        suffix = f"  [{shortcut}]" if shortcut else ""
        return f"{command.spec.category}: {command.spec.title}{suffix}"

    # -- activation ----------------------------------------------------------
    def eventFilter(self, watched, event):  # noqa: N802 - Qt naming
        if watched is self.search_edit and event.type() == event.Type.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._accept_selection()
                return True
            if event.key() in (Qt.Key_Down, Qt.Key_Up):
                # Let the list react to the arrows while the caret stays in the box.
                row = self.list_widget.currentRow()
                step = 1 if event.key() == Qt.Key_Down else -1
                target = max(0, min(self.list_widget.count() - 1, row + step))
                if self.list_widget.count():
                    self.list_widget.setCurrentRow(target)
                return True
        return super().eventFilter(watched, event)

    def _accept_selection(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            self.reject()
            return
        command_id = item.data(_COMMAND_ROLE)
        self.accept()
        if command_id:
            self.command_requested.emit(str(command_id))

    def show_filtered(self) -> None:
        """Open with the filter cleared and focus in the search box."""
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self._refilter("")
        self.search_edit.setFocus()
        self.search_edit.selectAll()
        self.show()
        self.raise_()
        self.activateWindow()
