"""The single copy path for read-only tables and trees.

One shortcut, one text shape. Copying never mutates the view and an empty
selection leaves the clipboard untouched.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import QAbstractItemView, QTableView, QTreeView

_COPY_SHORTCUT = QKeySequence.StandardKey.Copy


def install_copy_support(view: QAbstractItemView) -> None:
    """Add a widget-scoped Copy shortcut (fires only while the view has focus)."""
    copy_action = QAction(view)
    copy_action.setObjectName("copyAction")
    copy_action.setShortcut(_COPY_SHORTCUT)
    copy_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    copy_action.triggered.connect(lambda: copy_selection(view))
    view.addAction(copy_action)


def selection_text(view: QAbstractItemView) -> str:
    """TSV of the selected cells (or whole rows for a tree), in visual order."""
    indexes = view.selectionModel().selectedIndexes() if view.selectionModel() else []
    if not indexes:
        return ""
    rows: dict[int, dict[int, str]] = {}
    for index in indexes:
        if not index.isValid():
            continue
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        rows.setdefault(index.row(), {})[index.column()] = text
    lines = []
    for row in sorted(rows):
        columns = rows[row]
        lines.append("\t".join(columns[column] for column in sorted(columns)))
    return "\n".join(lines)


def copy_selection(view: QAbstractItemView) -> str:
    text = selection_text(view)
    if not text:
        return ""
    clipboard = QGuiApplication.clipboard()
    if clipboard is not None:
        clipboard.setText(text)
    return text


def install_table_copy(table: QTableView) -> None:
    install_copy_support(table)


def install_tree_copy(tree: QTreeView) -> None:
    install_copy_support(tree)
