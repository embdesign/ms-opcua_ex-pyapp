"""Headless GUI history-tab tests."""

from __future__ import annotations

import time

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.main_window import MainWindow
from opcua_workbench.models import (
    ConditionState,
    ConditionStateSnapshot,
    EventNotification,
    HistoryResult,
    ValueSnapshot,
)
from opcua_workbench.opcua.client_service import OpcUaService

from .gui_support import connect_window, free_port, start_demo_server, stop_demo_server


def test_history_tab_reads_raw_history_and_reports_missing_history(qapp, tmp_path) -> None:
    port = free_port()
    server = start_demo_server(port, "--history")
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    try:
        connect_window(window, port, qapp)
        tab = window.history_page
        window.show_tab(tab)

        # Let the demo's once-per-second updates land in the in-memory history.
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.03)

        # Take the node from the address-space selection.
        window.browser_page.load_node("ns=2;s=Temperature")
        qapp.processEvents()
        tab.use_selection_btn.click()
        assert tab.node_edit.text() == "ns=2;s=Temperature"

        tab.read_btn.click()
        deadline = time.monotonic() + 30
        while tab.values_table.rowCount() == 0 and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.03)
        assert tab.values_table.rowCount() > 0, tab.status_label.text()
        assert "value(s)" in tab.summary_label.text()
        assert tab.values_table.item(0, 1).text().endswith("Z")
        assert tab.values_table.item(0, 3).text() == "Good"

        # Temperature is numeric, so the same result is drawn as a trend: the chart
        # plots the returned values and states what it left out.
        series = tab.trend_chart.series
        assert series.is_empty is False
        assert len(series.points) == tab.values_table.rowCount()
        assert series.time_based is True
        assert "Trend of" in tab.summary_label.text()

        # A node the demo does not historize returns no values, not an error.
        tab.node_edit.setText("ns=2;s=Pressure")
        tab.read_btn.click()
        deadline = time.monotonic() + 30
        while "Historizing = false" not in tab.status_label.text() and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.03)
        assert "Historizing = false" in tab.status_label.text(), tab.status_label.text()
        assert tab.values_table.rowCount() == 0
        assert tab.trend_chart.series.is_empty is True

        # Clearing drops both views.
        tab.clear_btn.click()
        assert tab.values_table.rowCount() == 0
        assert tab.trend_chart.series.is_empty is True
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()
        stop_demo_server(server)


def test_alarm_summary_table_renders_states_and_missing_ones(qapp) -> None:
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore())
    window = MainWindow(runner, service, AppSettings())
    try:
        tab = window.events_page
        tab._fill_condition_states(
            ConditionStateSnapshot(
                conditions=[
                    ConditionState(
                        node_id="ns=2;s=PumpCondition",
                        condition_name="PumpCondition",
                        acked_state="Acknowledged",
                        acked_id=True,
                        confirmed_state="Unconfirmed",
                        confirmed_id=False,
                        enabled_state="Enabled",
                        enabled_id=True,
                        missing=["Retain"],
                        last_severity=700,
                    )
                ]
            )
        )

        assert tab.state_table.rowCount() == 1
        assert tab.state_table.item(0, 0).text() == "ns=2;s=PumpCondition"
        assert tab.state_table.item(0, 2).text() == "Acknowledged"
        assert tab.state_table.item(0, 5).text() == "not exposed"
        assert "Retain" in tab.state_table.item(0, 7).text()

        # Only an event with a condition identity contributes a condition node.
        plain = EventNotification(sequence=1, message="plain")
        condition = EventNotification(
            sequence=2, message="condition", condition_node_id="ns=2;s=PumpCondition"
        )
        tab._append_event_row(plain, stored=False)
        tab._append_event_row(condition, stored=False)
        tab._append_event_row(condition, stored=True)
        assert tab._condition_node_ids() == ["ns=2;s=PumpCondition"]
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()


def test_history_values_export_as_the_same_document_the_cli_writes(qapp, tmp_path, monkeypatch) -> None:
    """The export is the read result the table shows - no session, no second read."""
    from PySide6.QtWidgets import QFileDialog

    from opcua_workbench.exporters.history_log import HISTORY_COLUMNS

    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    try:
        tab = window.history_page
        window.show_tab(tab)
        assert tab.export_btn.isEnabled() is False

        tab._fill(
            HistoryResult(
                node_id="ns=2;s=Temperature",
                historizing=True,
                values=[
                    ValueSnapshot(value=21.5, source_timestamp="2026-11-21T10:00:00.000Z"),
                    ValueSnapshot(value=22.0, source_timestamp="2026-11-21T10:00:01.000Z"),
                ],
            )
        )
        qapp.processEvents()
        assert tab.export_btn.isEnabled() is True

        target = tmp_path / "history.csv"
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), "CSV (*.csv)")
        )
        tab.export_btn.click()
        deadline = time.monotonic() + 20
        while "Exported" not in tab.status_label.text() and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.03)

        assert target.exists(), tab.status_label.text()
        rows = target.read_text(encoding="utf-8-sig").splitlines()
        assert rows[0] == ",".join(HISTORY_COLUMNS)
        assert len(rows) == 3  # header + the two values the table held
        assert "Exported 2 value(s)" in tab.status_label.text()
        # Exporting is a local file write: still no session.
        assert service.is_connected is False
        # An empty table has nothing to export.
        tab.clear_btn.click()
        assert tab.export_btn.isEnabled() is False
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()


def _wait(qapp, predicate, timeout: float = 20.0, message: str = "condition") -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.03)
    return predicate()


def _stage_update(tab, *, action: str = "insert") -> None:
    """Put the page in a state where a history update would be valid."""
    tab.node_edit.setText("ns=2;s=Temperature")
    index = tab.update_action_combo.findData(action)
    tab.update_action_combo.setCurrentIndex(index)
    if action != "delete":
        tab.update_entries_edit.setPlainText("2026-11-21T10:00:00Z=21.5")


def test_the_master_enable_gates_the_history_update_but_not_a_read(qapp, tmp_path, monkeypatch) -> None:
    """With the master enable off (the default) the update button is dead.

    Reading history, the trend and the export stay available so an operator can
    still inspect a node, a banner names the setting that owns the disabled send,
    and a programmatic call cannot send either — it refuses and names the setting.
    """
    from PySide6.QtWidgets import QMessageBox

    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    # The default AppSettings has the master enable off.
    window = MainWindow(runner, service, AppSettings())
    window.show()
    try:
        tab = window.history_page
        window.show_tab(tab)
        # A connected page (no session needed): the send controls follow the enable.
        tab.set_connected(True)
        _stage_update(tab)
        qapp.processEvents()

        # The guarded update is dead while the enable is off; the read stays live.
        assert tab.history_write_btn.isEnabled() is False
        assert tab.read_btn.isEnabled() is True

        # The banner names the setting that owns the disabled send.
        assert not tab.disabled_banner.isHidden()
        assert "Allow guarded operations" in tab.disabled_banner.text()

        # A programmatic update cannot bypass the gate: it refuses and names the
        # setting, and never reaches a confirmation dialog.
        def fail_dialog(*args: object, **kwargs: object) -> None:
            raise AssertionError("a blocked history update must not open a dialog")

        monkeypatch.setattr(QMessageBox, "question", fail_dialog)
        tab._on_history_write()
        assert _wait(
            qapp, lambda: "Allow guarded operations" in tab.status_label.text(), message="refusal"
        )

        # Turning the enable on (as the settings dialog does) unlocks the send
        # without a rebuild and hides the banner.
        window._settings.guarded_operations_enabled = True
        tab.refresh_master_enable()
        assert tab.history_write_btn.isEnabled() is True
        assert tab.disabled_banner.isHidden()
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()


def test_a_history_update_is_previewed_then_sent_once_after_confirmation(
    qapp, tmp_path, monkeypatch
) -> None:
    """The update previews, asks for confirmation, and sends exactly one request."""
    from opcua_workbench.gui.tabs import history_tab as history_tab_module
    from opcua_workbench.models import HistoryUpdateOutcome
    from opcua_workbench.opcua.write_service import Inspection

    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings(guarded_operations_enabled=True))
    try:
        tab = window.history_page
        window.show_tab(tab)
        tab.set_connected(True)
        _stage_update(tab)
        qapp.processEvents()
        assert tab.history_write_btn.isEnabled() is True

        previews: list[object] = []
        sent: list[tuple[object, dict[str, object]]] = []
        confirmed: list[str] = []

        async def fake_preview(config: object) -> Inspection:
            previews.append(config)
            return Inspection(ok=True, detail="would insert 1 value(s) in ns=2;s=Temperature")

        async def fake_write_history(config: object, *, reference: str = "") -> HistoryUpdateOutcome:
            sent.append((config, {"reference": reference}))
            return HistoryUpdateOutcome(
                action="insert",
                node_id="ns=2;s=Temperature",
                status="passed",
                sent=True,
                entries_sent=1,
                verified=True,
            )

        monkeypatch.setattr(service, "history_update_preview", fake_preview)
        monkeypatch.setattr(service, "write_history", fake_write_history)

        # A refused preview sends nothing and asks no confirmation.
        async def refused_preview(config: object) -> Inspection:
            previews.append(config)
            return Inspection(ok=False, detail="the value does not parse")

        monkeypatch.setattr(service, "history_update_preview", refused_preview)
        monkeypatch.setattr(
            history_tab_module, "ask_confirmation", lambda *a, **k: confirmed.append("asked") or False
        )
        tab._on_history_write()
        assert _wait(
            qapp, lambda: "not sent" in tab.status_label.text().lower(), message="preview refusal"
        )
        assert sent == []
        assert previews and confirmed == []  # a refused preview never reaches the dialog

        # Declining the confirmation sends nothing.
        monkeypatch.setattr(service, "history_update_preview", fake_preview)
        monkeypatch.setattr(
            history_tab_module, "ask_confirmation", lambda *a, **k: False
        )
        tab._on_history_write()
        assert _wait(qapp, lambda: "cancelled" in tab.status_label.text().lower(), message="declined")
        assert sent == []

        # Confirming submits exactly one update with the operator-dialog authority.
        monkeypatch.setattr(history_tab_module, "ask_confirmation", lambda *a, **k: True)
        tab._on_history_write()
        assert _wait(qapp, lambda: bool(sent), message="update submitted")
        assert len(sent) == 1
        assert sent[0][1]["reference"] == "history-tab update"
        assert _wait(
            qapp, lambda: "passed" in tab.status_label.text().lower(), message="update reported"
        ), tab.status_label.text()
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()
