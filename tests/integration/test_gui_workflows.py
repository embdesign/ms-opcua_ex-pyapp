"""Headless GUI workflows: connect/download, tests tab, NodeSet2 export, guarded write, endpoint list."""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QFileDialog

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.main_window import MainWindow
from opcua_workbench.opcua.client_service import OpcUaService
from opcua_workbench.operator_text import DOWNLOAD_SESSION_LOSS_HINT

from .gui_support import connect_window, free_port, start_demo_server, stop_demo_server


def _wait_for_export(qapp, predicate, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.03)
    qapp.processEvents()


def test_connect_browse_and_download_through_the_tabs(qapp, tmp_path) -> None:
    port = free_port()
    server = start_demo_server(port)
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    try:
        connect_window(window, port, qapp)
        assert service.is_connected, window.connection_page.error_label.text()

        # The browser loads the Objects folder automatically after connecting.
        deadline = time.monotonic() + 20
        root = None
        while time.monotonic() < deadline:
            qapp.processEvents()
            root = window.browser_page.tree.topLevelItem(0)
            if root is not None and root.childCount() > 0:
                break
            time.sleep(0.03)
        assert root is not None and root.childCount() > 0
        names = [root.child(i).text(0) for i in range(root.childCount())]
        assert "Plant" in names

        # Download through the Export tab with a small budget.
        window.export_page.max_nodes_spin.setValue(120)
        window.export_page.batch_size_spin.setValue(20)
        window.export_page._on_download()
        deadline = time.monotonic() + 45
        while window.export_page.snapshot is None and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.03)

        snapshot = window.export_page.snapshot
        assert snapshot is not None, window.export_page.status_label.text()
        assert 0 < len(snapshot.nodes) <= 120
        assert "max_nodes" in snapshot.limits_hit
        assert window.export_page.summary_view.toPlainText().strip() != ""
        coverage = window.export_page.coverage_view.toPlainText()
        assert "Details panel only:" in coverage
        assert "only when 'device attributes' is enabled" in coverage
        assert "NOT included:   variable values" in coverage
        assert "max_nodes" in coverage
        assert "NodeSet2" in coverage
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()
        stop_demo_server(server)


def test_tests_tab_runs_suite_and_enables_reports(qapp, tmp_path, monkeypatch) -> None:
    port = free_port()
    server = start_demo_server(port)
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    try:
        connect_window(window, port, qapp)
        assert service.is_connected, window.connection_page.error_label.text()

        window.show_tab(window.tests_page)
        tab = window.tests_page
        assert tab.run_btn.isEnabled()
        assert tab.export_json_btn.isEnabled() is False  # nothing to export yet

        tab.variable_edit.setText("ns=2;s=Temperature")
        tab.window_spin.setValue(2.0)
        tab.latency_spin.setValue(3)
        tab._on_run()

        deadline = time.monotonic() + 60
        while tab.run_result is None and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.03)

        run = tab.run_result
        assert run is not None, tab.status_label.text()
        assert run.summary()["failed"] == 0
        assert tab.results_table.rowCount() == len(run.checks) == 11
        assert tab.export_json_btn.isEnabled() and tab.export_html_btn.isEnabled()
        assert "passed" in tab.summary_label.text()

        tab.results_table.selectRow(0)
        qapp.processEvents()
        details = tab.details_view.toPlainText()
        assert "Endpoint discovery" in details
        assert "StatusCodes" in details or "Data:" in details

        for kind in ("json", "html"):
            target = tmp_path / f"functional-report.{kind}"
            monkeypatch.setattr(
                QFileDialog,
                "getSaveFileName",
                staticmethod(lambda *args, _target=target, **kwargs: (str(_target), "")),
            )
            tab._export(kind)
            _wait_for_export(qapp, target.exists)
            assert target.is_file(), tab.status_label.text()
            assert "Wrote" in tab.status_label.text()
        assert json.loads((tmp_path / "functional-report.json").read_text(encoding="utf-8"))[
            "format"
        ] == "opcua-functional-test-report"
        assert "OPC UA functional test report" in (tmp_path / "functional-report.html").read_text(
            encoding="utf-8"
        )
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()
        stop_demo_server(server)


def test_export_tab_reports_an_incomplete_download_as_incomplete(qapp, tmp_path, monkeypatch) -> None:
    """A lost session must never be presented as a finished download."""
    from opcua_workbench.models import AddressSpace, NodeRecord

    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    try:
        tab = window.export_page
        window.show_tab(tab)

        # A new download starts from empty counters, not from the previous run's numbers.
        tab.counters_label.setText("stale numbers")
        monkeypatch.setattr(AsyncRunner, "submit", lambda *args, **kwargs: None)
        tab._on_download()
        assert tab.counters_label.text() == ""

        snapshot = AddressSpace(
            endpoint_url="opc.tcp://device:4840",
            nodes={
                "ns=2;s=Plant": NodeRecord(node_id="ns=2;s=Plant", node_class="Object"),
                "ns=2;s=Line1": NodeRecord(node_id="ns=2;s=Line1", node_class="Object"),
            },
        )
        snapshot.errors.append("ConnectionError: client is disconnected")
        snapshot.inaccessible["ns=2;s=Denied"] = "BadCommunicationError (client is disconnected)"

        tab._on_download_done(snapshot)

        status = tab.status_label.text()
        assert "Download incomplete" in status
        assert "client is disconnected" in status
        assert "2 node(s) and 0 reference(s) were collected" in status
        assert "1 node(s) could not be browsed" in status
        assert DOWNLOAD_SESSION_LOSS_HINT in status
        assert tab.counters_label.text() == "nodes 2 · references 0 (final)"
        assert "Errors" in tab.summary_view.toPlainText()
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()


def test_export_tab_writes_json_and_csv_for_a_downloaded_snapshot(qapp, tmp_path, monkeypatch) -> None:
    port = free_port()
    server = start_demo_server(port)
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    try:
        connect_window(window, port, qapp)
        tab = window.export_page
        tab.subtree_radio.setChecked(True)
        tab.subtree_edit.setText("ns=2;s=Line1")
        tab._on_download()
        _wait_for_export(qapp, lambda: tab.snapshot is not None, timeout=45.0)
        assert tab.snapshot is not None, tab.status_label.text()

        for kind in ("json", "csv"):
            target = tmp_path / f"address-space.{kind}"
            monkeypatch.setattr(
                QFileDialog,
                "getSaveFileName",
                staticmethod(lambda *args, _target=target, **kwargs: (str(_target), "")),
            )
            tab._export(kind)
            _wait_for_export(qapp, target.exists)
            assert target.is_file(), tab.status_label.text()
            assert "Wrote" in tab.status_label.text()

        document = json.loads((tmp_path / "address-space.json").read_text(encoding="utf-8"))
        assert document["format_version"] == 3
        assert "ns=2;s=Line1" in document["nodes"]
        with (tmp_path / "address-space.csv").open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert {row["node_id"] for row in rows} == set(document["nodes"])
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()
        stop_demo_server(server)


def test_export_tab_writes_nodeset2_for_a_downloaded_snapshot(qapp, tmp_path, monkeypatch) -> None:
    port = free_port()
    server = start_demo_server(port)
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    target = Path(tmp_path) / "browser-model.xml"
    try:
        connect_window(window, port, qapp)
        assert service.is_connected, window.connection_page.error_label.text()

        tab = window.export_page
        window.show_tab(tab)
        # Without a snapshot there is nothing to export.
        assert tab.export_nodeset_btn.isEnabled() is False
        assert tab.dependencies_check.isChecked() is True
        assert tab.max_dependencies_spin.value() > 0

        tab.subtree_radio.setChecked(True)
        tab.subtree_edit.setText("i=85")
        tab.max_nodes_spin.setValue(400)
        tab.batch_size_spin.setValue(20)
        tab._on_download()
        deadline = time.monotonic() + 45
        while tab.snapshot is None and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.03)
        assert tab.snapshot is not None, tab.status_label.text()
        assert tab.export_nodeset_btn.isEnabled() is True

        monkeypatch.setattr(
            QFileDialog,
            "getSaveFileName",
            staticmethod(lambda *args, **kwargs: (str(target), "NodeSet2 XML (*.xml)")),
        )
        tab._on_export_nodeset()
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            qapp.processEvents()
            if target.exists() and "NodeSet2 XML" in tab.summary_view.toPlainText():
                break
            time.sleep(0.03)

        assert target.is_file(), tab.status_label.text()
        text = target.read_text(encoding="utf-8")
        assert "UANodeSet" in text
        assert "urn:opcua-workbench:demo" in text
        assert "NodeSet2 XML" in tab.summary_view.toPlainText()
        assert tab.export_nodeset_btn.isEnabled() is True
    finally:
        window.shutdown()
        runner.run_until_complete(service.shutdown, timeout=8.0)
        runner.stop()
        stop_demo_server(server)


@pytest.mark.parametrize("include_values", [False, True])
def test_nodeset_config_reflects_the_widgets(qapp, tmp_path, include_values) -> None:
    runner = AsyncRunner()
    runner.start()
    service = OpcUaService(trust_store=TrustStore(tmp_path / "trust.json"))
    window = MainWindow(runner, service, AppSettings())
    try:
        tab = window.export_page
        tab.include_values_check.setChecked(include_values)
        tab.dependencies_check.setChecked(False)
        tab.max_dependencies_spin.setValue(17)
        tab.schema_edit.setText("  ")

        config = tab._nodeset_config()

        assert config.include_values is include_values
        assert config.include_dependencies is False
        assert config.max_dependency_nodes == 17
        assert config.schema_path is None

        # Description control is a download (snapshot) option, default on.
        assert tab._collect_config().include_description is True
        tab.include_description_check.setChecked(False)
        assert tab._collect_config().include_description is False
    finally:
        window.shutdown()
        runner.stop()
