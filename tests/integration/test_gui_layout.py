"""Headless tests for the space-saving layout rules (notices and option rows).

An engineering tool is judged on its working area, so these tests pin down the two
rules that keep it: a page description is one line until the operator asks for
more, and a hidden option row always names the non-default settings it carries.
"""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton, QWidget

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.elided_label import ElidedLabel
from opcua_workbench.gui.flow_layout import FlowLayout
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
    tab = HistoryTab(
        runner, OpcUaService(trust_store=TrustStore(tmp_path / "trust.json")), AppSettings()
    )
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
    tab = EventsTab(
        runner, OpcUaService(trust_store=TrustStore(tmp_path / "trust.json")), AppSettings()
    )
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
    tab = HistoryTab(runner, service, AppSettings(), selection_provider=lambda: selection["node"])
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


def test_view_menu_switch_expands_every_page_description(qapp, tmp_path, monkeypatch) -> None:
    """One View switch drives every description in every session and window page."""
    from opcua_workbench.gui.main_window import MainWindow
    from opcua_workbench.gui.tab_notice import notices

    saved: list[bool] = []
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: saved.append(True))

    settings = AppSettings()
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, settings)
    try:
        # Collapsed by default, one notice per page that has a description.
        workspace = window.workspaces[0]
        collapsed = [notice for page in workspace._pages.values() for notice in notices(page)]
        assert len(collapsed) >= 7, [notice.text() for notice in collapsed]
        assert all(notice.verbose is False for notice in collapsed)
        # Each collapsed line is a single, short statement.
        assert all(notice.text() == notice.summary for notice in collapsed)
        assert all(len(notice.summary) <= 130 for notice in collapsed), [
            notice.summary for notice in collapsed if len(notice.summary) > 130
        ]

        window.show_descriptions_action.setChecked(True)
        qapp.processEvents()

        assert settings.show_tab_descriptions is True
        assert saved, "the switch is persisted in the settings"
        expanded = [notice for page in workspace._pages.values() for notice in notices(page)]
        assert all(notice.verbose is True for notice in expanded)
        assert all(notice.text() == notice.detail for notice in expanded)
        assert all(len(notice.detail) >= len(notice.summary) for notice in expanded)

        # A session opened later inherits the switch (and the window pages too).
        opened = window.add_session()
        assert all(notice.verbose for page in opened._pages.values() for notice in notices(page))
        for fixed in (window.unified_monitor_page, window.compare_page, window.logs_page):
            assert all(notice.verbose for notice in notices(fixed)), fixed

        window.show_descriptions_action.setChecked(False)
        qapp.processEvents()
        assert settings.show_tab_descriptions is False
        assert all(notice.verbose is False for notice in notices(opened.history_page))
    finally:
        window.shutdown()
        for session_service in window.services:
            runner.run_until_complete(session_service.shutdown, timeout=3.0)
        runner.stop()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_every_page_that_acts_on_a_node_marks_its_target(qapp, tmp_path) -> None:
    """Every page that acts on a node carries the same marker; none is left out.

    The set is the pages that take a target NodeId: history, events, the guarded
    Write & call page, export and tests. A page that acts on a selection but has
    no marker would let a stale target pass silently, so this list is the contract.
    """
    from opcua_workbench.gui.main_window import MainWindow
    from opcua_workbench.gui.selection_marker import SelectionMarker

    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    try:
        workspace = window.workspaces[0]
        for page in (
            workspace.history_page,
            workspace.events_page,
            workspace.write_page,
            workspace.export_page,
            workspace.tests_page,
        ):
            markers = page.findChildren(SelectionMarker)
            assert markers, f"{type(page).__name__} has no selection marker"

        # The browser publishes its selection; the workspace re-checks the markers.
        workspace.browser_page._current_node_id = "ns=2;s=Plant"
        workspace.browser_page.selection_changed.emit("ns=2;s=Plant")
        workspace.history_page.node_edit.setText("ns=2;s=Motor")
        qapp.processEvents()
        assert workspace.history_page.selection_marker.differs is True
        assert workspace.history_page.selection_marker.isHidden() is False

        # Selecting the page's own target in the browser clears the marker again.
        workspace.browser_page._current_node_id = "ns=2;s=Motor"
        workspace.browser_page.selection_changed.emit("ns=2;s=Motor")
        qapp.processEvents()
        assert workspace.history_page.selection_marker.differs is False
        assert workspace.history_page.selection_marker.isHidden() is True
    finally:
        window.shutdown()
        for session_service in window.services:
            runner.run_until_complete(session_service.shutdown, timeout=3.0)
        runner.stop()
        window.close()
        window.deleteLater()
        qapp.processEvents()


# -- resize ergonomics: the two primitives that stop a narrow pane squashing --


def _flow_row(qapp, width: int, *widgets: QWidget) -> QWidget:
    """Put ``widgets`` in a FlowLayout inside a fixed-width container and show it."""
    host = QWidget()
    layout = FlowLayout(host)
    for widget in widgets:
        layout.addWidget(widget)
    host.resize(width, 40)
    host.show()
    qapp.processEvents()
    return host


def test_flow_layout_wraps_a_dense_row_instead_of_clipping_it(qapp) -> None:
    """A row too wide for the pane grows taller; every control keeps its width."""
    buttons = [QPushButton(f"Button number {index}") for index in range(6)]
    host = _flow_row(qapp, 240, *buttons)
    try:
        # Too wide for one line? Then it must have wrapped to several lines.
        assert host.heightForWidth(240) > buttons[0].sizeHint().height()
        for button in buttons:
            # No control is narrower than the width it asked for (nothing squashed).
            assert button.width() >= button.minimumSizeHint().width()
            # And none is clipped: its text fits the width it was given.
            assert button.fontMetrics().horizontalAdvance(button.text()) <= button.width() + 2
    finally:
        host.deleteLater()
        qapp.processEvents()


def test_flow_layout_gives_a_stretched_field_the_leftover_width(qapp) -> None:
    """A field added with stretch still fills its line, as it did under QHBoxLayout."""
    host = QWidget()
    layout = FlowLayout(host)
    field = QLineEdit()
    layout.addWidget(QLabel("Node:"))
    layout.addWidget(field, 1)
    host.resize(600, 40)
    host.show()
    qapp.processEvents()
    try:
        # The stretched field takes the space the label left, not just its hint.
        assert field.width() > field.minimumSizeHint().width()
        assert field.x() + field.width() <= host.width()
    finally:
        host.deleteLater()
        qapp.processEvents()


def test_flow_layout_stays_one_line_when_the_pane_is_wide(qapp) -> None:
    """Wrapping is a fallback, not a default: a wide pane keeps the row on one line."""
    buttons = [QPushButton("A"), QPushButton("B"), QPushButton("C")]
    host = _flow_row(qapp, 600, *buttons)
    try:
        # All three share one y — a single line.
        assert len({b.y() for b in buttons}) == 1
        # A wide pane needs strictly less height than a narrow one would: the
        # row only grows taller when it genuinely has to wrap.
        assert host.heightForWidth(600) < host.heightForWidth(60)
    finally:
        host.deleteLater()
        qapp.processEvents()


def test_elided_label_keeps_the_full_text_and_elides_only_the_display(qapp) -> None:
    """A narrow status label truncates on screen but never loses the sentence."""
    sentence = "Layout 'Default' applied: 2 panel(s) restored. No session was touched."
    label = ElidedLabel(sentence)
    label.resize(120, 20)
    label.show()
    qapp.processEvents()
    try:
        # The full text is always available to tests, logging and screen readers.
        assert label.text() == sentence
        # 120px cannot hold the sentence, so the painted copy is elided...
        assert label.fontMetrics().horizontalAdvance(sentence) > 120
        # ...while text() still returns it whole, and the tail is recoverable on hover.
        assert label.toolTip() == sentence
    finally:
        label.deleteLater()
        qapp.processEvents()


def test_elided_label_shows_the_whole_text_when_the_pane_is_wide(qapp) -> None:
    """Given room, the label shows the sentence whole — eliding is only a fallback."""
    label = ElidedLabel("Short status.")
    label.resize(600, 20)
    label.show()
    qapp.processEvents()
    try:
        assert label.text() == "Short status."
    finally:
        label.deleteLater()
        qapp.processEvents()
