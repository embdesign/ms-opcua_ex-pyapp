"""The shared bounded row model, the compatibility shim and coalesced repaints.

These are the guarantees every converted table now relies on: the bound
evicts the oldest rows and counts it, the ``QTableWidget``-shaped surface keeps
reading and writing the model, and repaint requests collapse into one
callback. They need a Qt application (and a timer for the coalescing test), so
they live with the other GUI tests.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from opcua_workbench.gui.models_table import (
    DROP_NEWEST,
    Cell,
    CoalescedRepaint,
    ModelTable,
    RowModel,
)

PAYLOAD_ROLE = Qt.UserRole + 1


def _model(max_rows: int | None = None, overflow: str = "drop-oldest") -> RowModel:
    return RowModel(["A", "B"], max_rows=max_rows, overflow=overflow)


def _wait_until(condition: Callable[[], bool], timeout_ms: int = 5_000) -> bool:
    """Pump the event loop until ``condition`` holds or the budget runs out.

    A fixed ``QTest.qWait`` is too tight when the full suite runs the timer
    thread under load; polling keeps the assertion honest without making it
    flaky.
    """
    waited = 0
    while not condition() and waited < timeout_ms:
        QTest.qWait(10)
        waited += 10
    return condition()


def test_append_and_read_cells(qapp: QApplication) -> None:
    model = _model()
    assert model.append_row(["a", "b"]) == 0
    assert model.append_row([Cell(text="c"), "d"]) == 1
    assert model.cell_text(0, 0) == "a"
    assert model.cell_text(1, 1) == "d"
    assert model.data(model.index(0, 0), Qt.DisplayRole) == "a"
    assert model.headerData(0, Qt.Horizontal) == "A"
    assert model.rowCount() == 2 and model.columnCount() == 2


def test_bound_evicts_oldest_and_counts_dropped(qapp: QApplication) -> None:
    model = _model(max_rows=3)
    for index in range(5):
        model.append_row([str(index), ""])
    assert model.rowCount() == 3
    assert model.cell_text(0, 0) == "2"  # rows 0 and 1 were evicted
    assert model.dropped == 2


def test_drop_newest_refuses_and_counts(qapp: QApplication) -> None:
    model = _model(max_rows=2, overflow=DROP_NEWEST)
    assert model.append_row(["a", ""]) == 0
    assert model.append_row(["b", ""]) == 1
    assert model.append_row(["c", ""]) is None  # refused, not added
    assert model.rowCount() == 2
    assert model.dropped == 1
    assert model.append_rows([["d", ""], ["e", ""]]) == 0
    assert model.dropped == 3


def test_set_max_rows_shrinks_now(qapp: QApplication) -> None:
    model = _model()
    model.append_rows([[str(i), ""] for i in range(6)])
    assert model.set_max_rows(2) == 4
    assert model.rowCount() == 2
    assert model.dropped == 4


def test_clear_resets_rows_and_counter(qapp: QApplication) -> None:
    model = _model(max_rows=2)
    model.append_rows([[str(i), ""] for i in range(4)])
    assert model.dropped == 2
    model.clear()
    assert model.rowCount() == 0
    assert model.dropped == 0


def test_remove_rows_handles_gaps(qapp: QApplication) -> None:
    model = _model()
    model.append_rows([[str(i), ""] for i in range(5)])
    model.remove_rows([4, 0, 1])  # unsorted, with a contiguous block
    assert [model.cell_text(row, 0) for row in range(model.rowCount())] == ["2", "3"]


def test_resize_grows_with_empty_rows_and_truncates(qapp: QApplication) -> None:
    model = _model()
    model.append_row(["a", "b"])
    model.resize(3)
    assert model.rowCount() == 3
    assert model.cell_text(2, 0) == ""
    model.resize(1)
    assert model.rowCount() == 1
    assert model.cell_text(0, 0) == "a"


def test_set_cell_updates_and_stores_payload(qapp: QApplication) -> None:
    model = _model()
    model.append_row(["", ""])
    seen: list[tuple[int, int]] = []
    model.dataChanged.connect(lambda top, _bottom: seen.append((top.row(), top.column())))
    model.set_cell(0, 0, "x", tooltip="tip", data=(PAYLOAD_ROLE, object()))
    assert model.cell_text(0, 0) == "x"
    assert model.data(model.index(0, 0), Qt.ToolTipRole) == "tip"
    assert model.cell_data(0, 0, PAYLOAD_ROLE) is not None
    assert seen == [(0, 0)]


def test_model_is_read_only(qapp: QApplication) -> None:
    model = _model()
    model.append_row(["a", "b"])
    flags = model.flags(model.index(0, 0))
    assert not flags & Qt.ItemIsEditable


def test_set_rows_replaces_everything(qapp: QApplication) -> None:
    model = _model()
    model.append_row(["old", ""])
    model.set_rows([["1", "2"], ["3", "4"]])
    assert model.rowCount() == 2
    assert model.cell_text(0, 0) == "1"
    assert model.cell_text(1, 1) == "4"


def test_model_table_compat_surface(qapp: QApplication) -> None:
    table = ModelTable(["A", "B"], max_rows=10)
    table.insertRow(0)
    table.setItem(0, 0, "hello")
    handle = table.item(0, 0)
    assert handle is not None and handle.text() == "hello"
    handle.setText("changed")
    assert table.row_model.cell_text(0, 0) == "changed"
    handle.setData(PAYLOAD_ROLE, 42)
    assert table.item(0, 0).data(PAYLOAD_ROLE) == 42
    assert table.item(5, 0) is None  # out of range reads as no item
    table.setRowCount(0)
    assert table.rowCount() == 0


def test_model_table_emits_item_selection_changed(qapp: QApplication) -> None:
    table = ModelTable(["A"])
    table.row_model.append_row(["x"])
    fired: list[bool] = []
    table.itemSelectionChanged.connect(lambda: fired.append(True))
    table.selectRow(0)
    assert fired  # the QTableWidget-shaped signal still fires


def test_read_only_table_refuses_edits(qapp: QApplication) -> None:
    """Without editable columns, no cell is editable and setData refuses."""
    model = RowModel(["A", "B"])
    model.append_row(["a", "b"])
    assert model.flags(model.index(0, 0)) & Qt.ItemIsEditable == Qt.ItemFlag.NoItemFlags
    assert model.setData(model.index(0, 0), "typed", Qt.EditRole) is False
    assert model.cell_text(0, 0) == "a"


def test_declared_editable_column_edits_through_the_model(qapp: QApplication) -> None:
    """An editable column accepts a typed edit and writes it back to the model."""
    model = RowModel(["Argument", "Type", "Value"], editable_columns=[2])
    model.append_row(["speed", "Double", ""])
    assert model.editable_columns == frozenset({2})
    assert model.flags(model.index(0, 2)) & Qt.ItemIsEditable
    assert not model.flags(model.index(0, 0)) & Qt.ItemIsEditable
    assert model.setData(model.index(0, 2), "900", Qt.EditRole) is True
    assert model.cell_text(0, 2) == "900"
    # A read-only column still refuses.
    assert model.setData(model.index(0, 1), "Int32", Qt.EditRole) is False


def test_model_table_enables_editing_only_for_its_columns(qapp: QApplication) -> None:
    from PySide6.QtWidgets import QTableView

    plain = ModelTable(["A", "B"])
    assert plain.editTriggers() == QTableView.EditTrigger.NoEditTriggers

    editable = ModelTable(["Argument", "Type", "Value"], editable_columns=[2])
    assert editable.editTriggers() != QTableView.EditTrigger.NoEditTriggers
    editable.row_model.append_row(["speed", "Double", ""])
    # The view's edit path reaches the same model cell the page reads.
    assert editable.model().setData(editable.model().index(0, 2), "750", Qt.EditRole)
    assert editable.item(0, 2).text() == "750"
    assert editable.row_model.cell_text(0, 2) == "750"


def test_coalesced_repaint_merges_requests(qapp: QApplication) -> None:
    calls: list[int] = []
    repaint = CoalescedRepaint(lambda: calls.append(1), interval_ms=10)
    for _ in range(20):
        repaint.request()
    assert calls == []  # nothing paints before the interval elapses
    assert _wait_until(lambda: calls == [1])  # twenty requests, one repaint
    QTest.qWait(40)  # a quiet interval must not produce a second repaint
    assert calls == [1]
    repaint.request()
    repaint.flush()
    assert calls == [1, 1]
    repaint.request()
    repaint.stop()
    QTest.qWait(40)
    assert calls == [1, 1]  # stopped before the timer could fire
