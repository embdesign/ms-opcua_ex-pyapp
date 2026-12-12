"""The log dock keeps a bound and names every row it drops."""

from __future__ import annotations

from datetime import UTC, datetime

from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.log_dock import LogDock, LogListModel
from opcua_workbench.logging_setup import LogBus, LogEntry


def _entry(index: int) -> LogEntry:
    return LogEntry(
        created=datetime(2026, 12, 12, 12, 0, tzinfo=UTC),
        level_no=20,
        level="INFO",
        logger="test",
        message=f"line {index}",
    )


def test_the_model_keeps_only_the_capacity(qapp) -> None:
    model = LogListModel(capacity=3)
    for index in range(5):
        model.append_entry(_entry(index))
    assert model.rowCount() == 3
    assert model.dropped == 2
    assert [entry.message for entry in model.entries()] == ["line 2", "line 3", "line 4"]
    model.deleteLater()


def test_clearing_resets_the_dropped_counter(qapp) -> None:
    model = LogListModel(capacity=1)
    for index in range(3):
        model.append_entry(_entry(index))
    assert model.dropped == 2
    model.clear()
    assert model.rowCount() == 0
    assert model.dropped == 0
    model.deleteLater()


def test_the_count_line_names_dropped_rows(qapp) -> None:
    runner = AsyncRunner()
    dock = LogDock(LogBus(), runner)
    try:
        dock.model.capacity = 2
        for index in range(4):
            dock.entry_received.emit(_entry(index))
        qapp.processEvents()
        text = dock.count_label.text()
        assert "2 line(s)" in text
        assert "2 older line(s) dropped (keep 2)" in text
    finally:
        dock.shutdown()
        dock.deleteLater()
        qapp.processEvents()
