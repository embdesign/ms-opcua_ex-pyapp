"""Model/view tables: one bounded row model and one coalesced-repaint helper.

The workbench's high-volume views (live monitor, event log, merged monitor)
must not grow without bound and must not repaint per notification. This module
gives every table the same three guarantees:

* **Bounded.** A :class:`RowModel` with a ``max_rows`` bound evicts the oldest
  rows first (the operator is watching the newest values) and counts every
  eviction in ``dropped`` — the page says what was dropped, never smooths it
  over. ``overflow="drop-newest"`` refuses incoming rows instead, for views
  where keeping history matters more than the latest value.
* **Model/view.** Rows are plain :class:`Cell` records painted by ``QTableView``
  — no per-cell widget is allocated, so a fast-publishing variable costs paint
  time, not widget churn.
* **Coalesced.** :class:`CoalescedRepaint` merges repaint requests into one
  callback per interval, so the paint cost follows the screen, not the
  notification rate.

:class:`ModelTable` is the ``QTableView`` the pages embed. It keeps a small
compatibility surface (``rowCount``, ``item(r, c)``, ``selectRow``,
``setRowHidden`` …) so existing page code and tests keep working while the
fill paths move onto the model API. Copy support
(:mod:`opcua_workbench.gui.table_clipboard`) already reads through the model,
so it works here unchanged.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QTableView, QWidget

#: Overflow policies for a bounded model.
DROP_OLDEST = "drop-oldest"
DROP_NEWEST = "drop-newest"


@dataclass(slots=True)
class Cell:
    """One table cell: its text plus the decorations the model exposes as roles."""

    text: str = ""
    tooltip: str = ""
    foreground: QColor | None = None
    font: QFont | None = None
    word_wrap: bool = False
    #: Custom role -> value (payloads the page stores, e.g. a notification).
    data: dict[int, Any] = field(default_factory=dict)


class RowModel(QAbstractTableModel):
    """A bounded table model of plain :class:`Cell` records.

    ``max_rows`` evicts the oldest rows first and counts every eviction in
    :attr:`dropped`; the page reports the counter, it is never silently reset
    except by :meth:`clear` (which is an explicit operator action).
    """

    def __init__(
        self,
        headers: Sequence[str],
        max_rows: int | None = None,
        overflow: str = DROP_OLDEST,
        editable_columns: Iterable[int] = (),
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._headers = list(headers)
        self._rows: list[list[Cell]] = []
        self._max_rows = max_rows if max_rows is not None and max_rows > 0 else None
        self._overflow = overflow
        #: Columns the operator may type into (e.g. a method-call argument). The
        #: table stays read-only everywhere else; an editable column is the only
        #: way a cell changes through the view, and the edit writes straight back
        #: to the model so the page reads the same ``Cell`` the view painted.
        self._editable_columns = {column for column in editable_columns if column >= 0}
        #: Rows evicted by the bound (or refused, under drop-newest) since the
        #: last clear. The page names this number in its status line.
        self.dropped = 0

    # -- Qt model API --------------------------------------------------------
    def rowCount(self, parent: QModelIndex | None = None) -> int:  # noqa: N802 - Qt naming
        return 0 if parent is not None and parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex | None = None) -> int:  # noqa: N802 - Qt naming
        return 0 if parent is not None and parent.isValid() else len(self._headers)

    def headerData(  # noqa: N802 - Qt naming
        self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole
    ) -> Any:
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal and 0 <= section < len(self._headers):
            return self._headers[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid():
            return None
        cell = self._cell(index.row(), index.column())
        if cell is None:
            return None
        if role == Qt.DisplayRole or role == Qt.EditRole:
            return cell.text
        if role == Qt.ToolTipRole:
            return cell.tooltip or None
        if role == Qt.ForegroundRole:
            return cell.foreground
        if role == Qt.FontRole:
            return cell.font
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap) if cell.word_wrap else None
        return cell.data.get(role)

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        base = super().flags(index)
        if index.isValid() and index.column() in self._editable_columns:
            return base | Qt.ItemIsEditable
        return base & ~Qt.ItemIsEditable

    def setData(self, index: QModelIndex, value: Any, role: int = Qt.EditRole) -> bool:  # noqa: N802 - Qt naming
        """Write an edit back to the cell; only an editable column accepts one."""
        if not index.isValid() or role not in (Qt.EditRole, Qt.DisplayRole):
            return False
        if index.column() not in self._editable_columns:
            return False
        self.set_cell(index.row(), index.column(), "" if value is None else str(value))
        return True

    # -- bounds --------------------------------------------------------------
    @property
    def max_rows(self) -> int | None:
        return self._max_rows

    @property
    def editable_columns(self) -> frozenset[int]:
        """The columns the operator may type into (empty for a read-only table)."""
        return frozenset(self._editable_columns)

    def set_headers(self, headers: Sequence[str]) -> None:
        """Replace the header labels, padding or truncating rows to the new width."""
        self.beginResetModel()
        self._headers = list(headers)
        width = len(self._headers)
        self._rows = [
            row[:width] if len(row) >= width else [*row, *(Cell() for _ in range(width - len(row)))]
            for row in self._rows
        ]
        self.endResetModel()

    def set_max_rows(self, max_rows: int | None) -> int:
        """Apply a new bound now; returns how many rows the shrink evicted."""
        self._max_rows = max_rows if max_rows is not None and max_rows > 0 else None
        return self._evict_to_bound()

    def _evict_to_bound(self) -> int:
        if self._max_rows is None:
            return 0
        overflow = len(self._rows) - self._max_rows
        if overflow <= 0:
            return 0
        self.beginRemoveRows(QModelIndex(), 0, overflow - 1)
        del self._rows[:overflow]
        self.endRemoveRows()
        self.dropped += overflow
        return overflow

    # -- mutation ------------------------------------------------------------
    def clear(self) -> None:
        """Drop every row and the dropped counter (an explicit operator action)."""
        self.beginResetModel()
        self._rows.clear()
        self.dropped = 0
        self.endResetModel()

    def set_rows(self, rows: Iterable[Sequence[Any]]) -> None:
        """Replace every row. Values are strings or :class:`Cell` records."""
        built = [self._build_row(values) for values in rows]
        self.beginResetModel()
        self._rows = built
        self._evict_to_bound_quiet()
        self.endResetModel()

    def _evict_to_bound_quiet(self) -> None:
        if self._max_rows is not None and len(self._rows) > self._max_rows:
            overflow = len(self._rows) - self._max_rows
            del self._rows[:overflow]
            self.dropped += overflow

    def append_row(self, values: Sequence[Any]) -> int | None:
        """Append one row; returns its index, or ``None`` when drop-newest refused it."""
        if self._overflow == DROP_NEWEST and self._max_rows is not None and len(self._rows) >= self._max_rows:
            self.dropped += 1
            return None
        row = self._build_row(values)
        position = len(self._rows)
        self.beginInsertRows(QModelIndex(), position, position)
        self._rows.append(row)
        self.endInsertRows()
        self._evict_to_bound()
        return position

    def append_rows(self, rows: Iterable[Sequence[Any]]) -> int:
        """Append many rows in one signal batch; returns how many were kept."""
        incoming = [self._build_row(values) for values in rows]
        if not incoming:
            return 0
        if self._overflow == DROP_NEWEST and self._max_rows is not None:
            room = max(0, self._max_rows - len(self._rows))
            refused = len(incoming) - room
            if refused > 0:
                incoming = incoming[:room]
                self.dropped += refused
            if not incoming:
                return 0
        position = len(self._rows)
        self.beginInsertRows(QModelIndex(), position, position + len(incoming) - 1)
        self._rows.extend(incoming)
        self.endInsertRows()
        self._evict_to_bound()
        return len(incoming)

    def remove_rows(self, rows: Iterable[int]) -> None:
        """Remove the given row indices (any order, duplicates ignored)."""
        # Descending blocks: removing a lower block would shift the indices above it.
        for first, last in reversed(_contiguous_blocks(sorted(set(rows)))):
            self.beginRemoveRows(QModelIndex(), first, last)
            del self._rows[first : last + 1]
            self.endRemoveRows()

    def resize(self, row_count: int) -> None:
        """Grow with empty rows or truncate, mirroring ``QTableWidget.setRowCount``."""
        current = len(self._rows)
        if row_count == current:
            return
        if row_count < current:
            self.beginRemoveRows(QModelIndex(), row_count, current - 1)
            del self._rows[row_count:]
            self.endRemoveRows()
            return
        self.beginInsertRows(QModelIndex(), current, row_count - 1)
        width = len(self._headers)
        self._rows.extend([[Cell() for _ in range(width)] for _ in range(row_count - current)])
        self.endInsertRows()

    # -- cell access ---------------------------------------------------------
    def cell(self, row: int, column: int) -> Cell | None:
        return self._cell(row, column)

    def _cell(self, row: int, column: int) -> Cell | None:
        if 0 <= row < len(self._rows) and 0 <= column < len(self._headers):
            return self._rows[row][column]
        return None

    def cell_text(self, row: int, column: int) -> str:
        cell = self._cell(row, column)
        return cell.text if cell is not None else ""

    def cell_data(self, row: int, column: int, role: int) -> Any:
        cell = self._cell(row, column)
        return None if cell is None else cell.data.get(role)

    def set_cell(
        self,
        row: int,
        column: int,
        text: str | None = None,
        *,
        tooltip: str | None = None,
        foreground: QColor | None = None,
        clear_foreground: bool = False,
        font: QFont | None = None,
        word_wrap: bool | None = None,
        data: tuple[int, Any] | None = None,
    ) -> None:
        """Update one cell's text/decorations and emit ``dataChanged``."""
        cell = self._cell(row, column)
        if cell is None:
            return
        if text is not None:
            cell.text = text
        if tooltip is not None:
            cell.tooltip = tooltip
        if foreground is not None:
            cell.foreground = foreground
        if clear_foreground:
            cell.foreground = None
        if font is not None:
            cell.font = font
        if word_wrap is not None:
            cell.word_wrap = word_wrap
        if data is not None:
            role, value = data
            cell.data[role] = value
        index = self.index(row, column)
        self.dataChanged.emit(index, index)

    def set_row_data(self, row: int, role: int, value: Any, column: int = 0) -> None:
        """Store a payload on one cell (default: the row's first cell)."""
        self.set_cell(row, column, data=(role, value))

    def _build_row(self, values: Sequence[Any]) -> list[Cell]:
        row: list[Cell] = []
        for column in range(len(self._headers)):
            value = values[column] if column < len(values) else ""
            row.append(value if isinstance(value, Cell) else Cell(text="" if value is None else str(value)))
        return row


class CellHandle:
    """A read/write handle to one model cell, shaped like ``QTableWidgetItem``.

    Returned by :meth:`ModelTable.item` so page code and tests can keep using
    ``table.item(r, c).text()`` / ``.data(role)`` while the data lives in the
    model. Writes go straight through to the model (and emit ``dataChanged``).
    """

    __slots__ = ("_model", "_row", "_column")

    def __init__(self, model: RowModel, row: int, column: int) -> None:
        self._model = model
        self._row = row
        self._column = column

    def text(self) -> str:
        return self._model.cell_text(self._row, self._column)

    def data(self, role: int) -> Any:
        cell = self._model.cell(self._row, self._column)
        if cell is None:
            return None
        if role == Qt.DisplayRole:
            return cell.text
        if role == Qt.ToolTipRole:
            return cell.tooltip or None
        return cell.data.get(role)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt naming
        self._model.set_cell(self._row, self._column, text)

    def setToolTip(self, tooltip: str) -> None:  # noqa: N802 - Qt naming
        self._model.set_cell(self._row, self._column, tooltip=tooltip)

    def setForeground(self, color: QColor | None) -> None:  # noqa: N802 - Qt naming
        if color is None:
            self._model.set_cell(self._row, self._column, clear_foreground=True)
        else:
            self._model.set_cell(self._row, self._column, foreground=color)

    def setFont(self, font: QFont) -> None:  # noqa: N802 - Qt naming
        self._model.set_cell(self._row, self._column, font=font)

    def setData(self, role: int, value: Any) -> None:  # noqa: N802 - Qt naming
        self._model.set_cell(self._row, self._column, data=(role, value))


class ModelTable(QTableView):
    """A ``QTableView`` over one :class:`RowModel`, read-only by default.

    The constructor takes the headers and the row bound; pages fill through
    the model (``table.row_model``) and keep using the familiar view calls.
    ``mono_columns`` renders those columns in the monospace font, which most
    value/node tables want and which used to be per-item font churn.

    A table stays read-only unless it declares ``editable_columns`` — the
    single exception that lets an operator type into a cell (a method-call
    argument, say). Declaring one enables the edit triggers for exactly those
    columns; the edit writes back through ``RowModel.setData``, so the page
    still reads the value from the model, never from a per-cell widget.

    ``itemSelectionChanged`` mirrors the selection model so pages written
    against ``QTableWidget`` keep their connection; it is emitted on the GUI
    thread whenever the selected rows change.
    """

    #: Emitted when the selected rows change (mirrors QTableWidget).
    itemSelectionChanged = Signal()

    def __init__(
        self,
        headers: Sequence[str],
        *,
        max_rows: int | None = None,
        overflow: str = DROP_OLDEST,
        mono_columns: Iterable[int] = (),
        editable_columns: Iterable[int] = (),
        word_wrap: bool = False,
        accessible_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._row_model = RowModel(
            headers, max_rows=max_rows, overflow=overflow, editable_columns=editable_columns
        )
        self.setModel(self._row_model)
        self._mono_columns = set(mono_columns)
        self._word_wrap = word_wrap
        self.verticalHeader().setVisible(False)
        if self._row_model.editable_columns:
            # A declared editable column is the only exception to the read-only
            # rule: double-click or typing edits it, everything else stays a
            # read-only view. The edit lands in the model via ``setData``.
            self.setEditTriggers(
                QTableView.EditTrigger.DoubleClicked
                | QTableView.EditTrigger.EditKeyPressed
                | QTableView.EditTrigger.AnyKeyPressed
            )
        else:
            self.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.setWordWrap(word_wrap)
        self.selectionModel().selectionChanged.connect(self._emit_selection_changed)
        # A screen reader must announce what the table holds, never an empty name.
        # The headers already say it, so they are the default; a page may name
        # the table more precisely.
        name = accessible_name or ("Table: " + ", ".join(headers) if headers else "Table")
        self.setAccessibleName(name)
        self.horizontalHeader().setAccessibleName(name)

    def _emit_selection_changed(self, *_args: Any) -> None:
        self.itemSelectionChanged.emit()

    @property
    def row_model(self) -> RowModel:
        return self._row_model

    # -- QTableWidget-shaped compatibility -----------------------------------
    def setHorizontalHeaderLabels(self, labels: Iterable[str]) -> None:  # noqa: N802 - Qt naming
        """Replace the header labels (kept for QTableWidget-shaped call sites)."""
        self._row_model.set_headers(list(labels))

    def rowCount(self) -> int:  # noqa: N802 - Qt naming
        return self._row_model.rowCount()

    def currentRow(self) -> int:  # noqa: N802 - Qt naming
        """The current row, mirroring ``QTableWidget.currentRow`` (-1 when none)."""
        index = self.currentIndex()
        return index.row() if index.isValid() else -1

    def columnCount(self) -> int:  # noqa: N802 - Qt naming
        return self._row_model.columnCount()

    def item(self, row: int, column: int) -> CellHandle | None:
        if self._row_model.cell(row, column) is None:
            return None
        return CellHandle(self._row_model, row, column)

    def setRowCount(self, row_count: int) -> None:  # noqa: N802 - Qt naming
        if row_count <= 0:
            self._row_model.clear()
        else:
            self._row_model.resize(row_count)
            self._apply_column_fonts()

    def insertRow(self, row: int) -> None:  # noqa: N802 - Qt naming
        self._row_model.resize(self._row_model.rowCount() + 1)

    def removeRow(self, row: int) -> None:  # noqa: N802 - Qt naming
        self._row_model.remove_rows([row])

    def setRangeSelected(self, selection_range: Any, select: bool = True) -> None:  # noqa: N802 - Qt naming
        """Select/deselect a rectangular range (mirrors the QTableWidget helper)."""
        selection = self.selectionModel()
        if selection is None:  # pragma: no cover - a view always has a selection model
            return
        region = QItemSelection(
            self.model().index(selection_range.topRow(), selection_range.leftColumn()),
            self.model().index(selection_range.bottomRow(), selection_range.rightColumn()),
        )
        flag = QItemSelectionModel.SelectionFlag.Select if select else QItemSelectionModel.SelectionFlag.Deselect
        selection.select(region, flag)

    def setItem(self, row: int, column: int, value: Any) -> None:  # noqa: N802 - Qt naming
        """Store one cell. Accepts text, a :class:`CellHandle` or any item with ``text()``."""
        if value is None:
            text = ""
        elif isinstance(value, CellHandle):
            text = value.text()
        elif hasattr(value, "text"):  # a QTableWidgetItem-shaped object from an older call site
            text = str(value.text())
        else:
            text = str(value)
        self._row_model.set_cell(row, column, text)
        if column in self._mono_columns:
            self._row_model.set_cell(row, column, font=_mono())
        if self._word_wrap:
            self._row_model.set_cell(row, column, word_wrap=True)

    def setMonoColumns(self, columns: Iterable[int]) -> None:  # noqa: N802 - Qt naming
        self._mono_columns = set(columns)
        self._apply_column_fonts()

    def _apply_column_fonts(self) -> None:
        font = _mono()
        for row in range(self._row_model.rowCount()):
            for column in self._mono_columns:
                self._row_model.set_cell(row, column, font=font)


def _mono() -> QFont:
    from .theme import mono_font

    return mono_font(9)


class CoalescedRepaint(QObject):
    """Merge repaint requests: at most one callback per ``interval_ms``.

    ``request()`` is cheap and idempotent between flushes; the callback runs
    once per interval on the GUI thread. Pages call ``request()`` from every
    notification and pay for one repaint, not one per notification.
    """

    def __init__(self, callback: Callable[[], None], interval_ms: int = 60, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._callback = callback
        self._pending = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(max(1, int(interval_ms)))
        self._timer.timeout.connect(self._fire)

    def request(self) -> None:
        self._pending = True
        if not self._timer.isActive():
            self._timer.start()

    def flush(self) -> None:
        """Run a pending callback immediately (used before reads and on shutdown)."""
        self._timer.stop()
        self._fire()

    def stop(self) -> None:
        self._timer.stop()
        self._pending = False

    @property
    def pending(self) -> bool:
        return self._pending

    def _fire(self) -> None:
        if not self._pending:
            return
        self._pending = False
        self._callback()


def _contiguous_blocks(sorted_rows: list[int]) -> list[tuple[int, int]]:
    """Group sorted row indices into ``(first, last)`` contiguous blocks."""
    blocks: list[tuple[int, int]] = []
    for row in sorted_rows:
        if blocks and row == blocks[-1][1] + 1:
            blocks[-1] = (blocks[-1][0], row)
        else:
            blocks.append((row, row))
    return blocks
