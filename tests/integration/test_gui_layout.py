"""Headless tests for the space-saving layout rules (notices and option rows).

An engineering tool is judged on its working area, so these tests pin down the two
rules that keep it: a page description is one line until the operator asks for
more, and a hidden option row always names the non-default settings it carries.
"""

from __future__ import annotations

from PySide6.QtWidgets import QLabel

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.tab_notice import OptionsRow, TabNotice
from opcua_workbench.gui.tabs.events_tab import EventsTab
from opcua_workbench.gui.tabs.history_tab import HistoryTab
from opcua_workbench.opcua.client_service import OpcUaService

_SUMMARY = "One HistoryRead of one variable. Read-only."
_DETAIL = (
    "HistoryRead for one variable: an optional time range, an optional aggregate and a value cap. "
    "Read-only: no HistoryUpdate, no event history and no retry. The server decides whether a node "
    "has history and whether it computes aggregates."
)


def test_tab_notice_is_one_line_until_the_operator_asks_for_more(qapp) -> None:
    notice = TabNotice(_SUMMARY, _DETAIL)

    assert notice.text() == _SUMMARY
    assert notice.verbose is False
    # The full text stays reachable without changing the claim.
    assert notice.toolTip() == notice.detail
    assert notice.detail.startswith("HistoryRead for one variable")

    notice.set_verbose(True)
    assert notice.text() == notice.detail
    assert notice.toolTip() == ""

    notice.set_verbose(False)
    assert notice.text() == _SUMMARY


def test_options_row_names_the_settings_it_is_hiding(qapp) -> None:
    row = OptionsRow("Options")
    row.add_widget(QLabel("Aggregate:"))

    assert row.widget.isHidden() is True
    assert row.toggle_text() == "Options ▸"
    assert row.toggle.isChecked() is False

    row.set_active("average, max 5000")
    assert row.toggle_text() == "Options (average, max 5000) ▸"
    assert "average" in row.toggle.toolTip()

    row.set_visible(True)
    assert row.widget.isHidden() is False
    # Expanded: the fields speak for themselves, so the marker goes away.
    assert row.toggle_text() == "Options ▾"

    row.set_visible(False)
    assert row.widget.isHidden() is True
    assert "average" in row.toggle_text()


def test_options_row_shows_a_literal_ampersand_in_its_label(qapp) -> None:
    """Qt reads a single "&" as a mnemonic, so the button text doubles it."""
    row = OptionsRow("Download & options")

    # The plain label stays raw for tooltips and tests; only display is escaped.
    assert row.toggle_text() == "Download & options ▸"
    assert row.toggle.text() == "Download && options ▸"


def test_history_tab_hides_the_aggregate_and_the_value_cap_by_default(qapp, tmp_path) -> None:
    runner = AsyncRunner()
    tab = HistoryTab(runner, OpcUaService(trust_store=TrustStore(tmp_path / "trust.json")))
    try:
        # Defaults: nothing to announce, and the row stays out of the way.
        assert tab.options.widget.isHidden() is True
        assert tab.options.toggle_text() == "Options ▸"

        index = tab.aggregate_combo.findData("average")
        tab.aggregate_combo.setCurrentIndex(index)
        tab.interval_spin.setValue(1000.0)
        tab.max_spin.setValue(5000)
        qapp.processEvents()

        # A collapsed row names every non-default setting it carries.
        text = tab.options.toggle_text()
        assert "average / 1000 ms" in text
        assert "max 5000" in text
        assert text.endswith("▸")
        assert tab.options.widget.isHidden() is True

        tab.options.toggle.click()
        assert tab.options.widget.isHidden() is False
        assert tab.options.toggle_text() == "Options ▾"
    finally:
        tab.shutdown()


def test_events_tab_names_the_server_side_filter_while_it_is_hidden(qapp, tmp_path) -> None:
    runner = AsyncRunner()
    tab = EventsTab(runner, OpcUaService(trust_store=TrustStore(tmp_path / "trust.json")))
    try:
        assert tab.options.toggle_text() == "Filter ▸"

        tab.min_severity_spin.setValue(10)
        tab.fields_edit.setText("ConditionClassId, 2:Temperature")
        qapp.processEvents()

        text = tab.options.toggle_text()
        assert "2 extra field(s)" in text
        assert "severity ≥ 10" in text
        assert tab.options.widget.isHidden() is True

        # Clearing the filter clears the marker: nothing is being hidden.
        tab.min_severity_spin.setValue(0)
        tab.fields_edit.clear()
        qapp.processEvents()
        assert tab.options.toggle_text() == "Filter ▸"
    finally:
        tab.shutdown()


def test_selection_marker_speaks_only_when_the_target_differs(qapp, tmp_path) -> None:
    """A page keeps its own target; the marker only reports a divergence."""
    runner = AsyncRunner()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    selection = {"node": "ns=2;s=Plant"}
    tab = HistoryTab(runner, service, selection_provider=lambda: selection["node"])
    try:
        marker = tab.selection_marker
        # Nothing typed yet: no news, no space used.
        assert marker.differs is False
        assert marker.isHidden() is True

        tab.node_edit.setText("ns=2;s=Plant")
        qapp.processEvents()
        assert marker.differs is False
        assert marker.isHidden() is True

        tab.node_edit.setText("ns=2;s=Temperature")
        qapp.processEvents()
        assert marker.differs is True
        assert marker.isHidden() is False
        assert "ns=2;s=Plant" in marker.text()
        assert "ns=2;s=Temperature" in marker.toolTip()

        # The browser moving on re-checks every marker in the session.
        tab.node_edit.setText("ns=2;s=Plant")
        selection["node"] = "ns=2;s=Line1"
        marker.refresh()
        assert marker.differs is True

        # Taking the selection resolves it without any dialog.
        tab._on_use_selection()
        qapp.processEvents()
        assert marker.differs is False
        assert marker.isHidden() is True

        # Without a selection, or with an empty field, there is nothing to compare.
        selection["node"] = ""
        marker.refresh()
        assert marker.isHidden() is True
    finally:
        tab.shutdown()



def test_the_export_page_offers_device_attributes_and_the_compare_page_uses_them(qapp, tmp_path) -> None:
    """The device tolerance must make the download read what it compares."""
    from opcua_workbench.gui.tabs.compare_tab import TOLERANCE_LABELS
    from opcua_workbench.gui.tabs.export_tab import ExportTab

    settings = AppSettings()
    runner = AsyncRunner()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    export = ExportTab(runner, service, settings)
    try:
        # Off by default: the extra reads stay opt-in.
        assert export.include_device_attributes_check.isChecked() is False
        assert export._collect_config().include_device_attributes is False

        export.include_device_attributes_check.setChecked(True)
        assert export._collect_config().include_device_attributes is True
        # The project keeps the choice.
        state = export.export_state()
        assert state.include_device_attributes is True
        export.include_device_attributes_check.setChecked(False)
        export.apply_export_state(state)
        assert export.include_device_attributes_check.isChecked() is True
    finally:
        export.shutdown()

    # The tolerance ladder names the device level and the download follows it.
    values = [value for value, _label in TOLERANCE_LABELS]
    assert values == ["functional", "strict", "device"]
    assert all(label for _value, label in TOLERANCE_LABELS)
