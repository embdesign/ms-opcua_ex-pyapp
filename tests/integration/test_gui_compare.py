"""Compare activity: two saved snapshots, one result, one report."""

from __future__ import annotations

import json
from pathlib import Path

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.exporters import write_address_space
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.compare_page import ComparePage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus
from opcua_workbench.models import (
    AddressSpace,
    Edge,
    NamespaceEntry,
    NodeRecord,
    TraversalConfig,
)

from .gui_support import pump_until


def _snapshot(value: str, endpoint: str = "opc.tcp://demo:4840") -> AddressSpace:
    space = AddressSpace(
        endpoint_url=endpoint,
        roots=["i=85"],
        namespaces=[NamespaceEntry(0, "http://opcfoundation.org/UA/"), NamespaceEntry(2, "urn:demo")],
        config=TraversalConfig(
            start_node_ids=["i=85"], include_values=True, include_description=False
        ).normalised(),
    )
    space.nodes["i=85"] = NodeRecord(
        node_id="i=85",
        browse_name="Objects",
        display_name="Objects",
        node_class="Object",
        namespace_uri="http://opcfoundation.org/UA/",
    )
    space.nodes["ns=2;s=Temperature"] = NodeRecord(
        node_id="ns=2;s=Temperature",
        browse_name="Temperature",
        display_name="Temperature",
        node_class="Variable",
        data_type="i=11",
        value_rank="-1 (scalar)",
        value_text=value,
        namespace_uri="urn:demo",
        depth=1,
    )
    space.edges.append(Edge("i=85", "ns=2;s=Temperature", "i=47"))
    return space


def test_compare_activity_loads_compares_and_exports(qapp, tmp_path) -> None:
    reference_path = write_address_space(tmp_path / "reference.json", _snapshot("21.5"))
    candidate_path = write_address_space(tmp_path / "candidate.json", _snapshot("22.0"))

    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
    window = WorkbenchWindow(
        runner=runner,
        manager=manager,
        settings=AppSettings(),
        layouts=LayoutStore(tmp_path / "layouts.json"),
        log_bus=LogBus(),
    )
    try:
        window.show()
        page = window._open_activity("compare")
        assert isinstance(page, ComparePage)

        page.load_side("reference", reference_path)
        page.load_side("candidate", candidate_path)
        assert pump_until(
            qapp,
            lambda: page.space("reference") is not None and page.space("candidate") is not None,
            30,
        ), page.status_label.text()

        assert "2 node(s)" in page.reference_label.text()
        page.compare()
        assert pump_until(qapp, lambda: page.result is not None, 30), page.status_label.text()

        result = page.result
        assert result is not None
        assert result.changed == 1
        assert page.model.rowCount() == 1
        assert "1 changed" in page.status_label.text()
        assert "like-for-like" in page.status_label.text()

        report = tmp_path / "comparison.json"
        page.export_to(report)
        assert pump_until(qapp, lambda: "Wrote" in page.status_label.text(), 30), page.status_label.text()
        payload = json.loads(Path(report).read_text(encoding="utf-8"))
        assert payload["format"] == "opcua-workbench-comparison"
        assert payload["summary"]["changed"] == 1
        assert payload["scope"]["like_for_like"] is True
    finally:
        window.shutdown()
        manager.shutdown()
        runner.stop()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_compare_needs_both_sides(qapp, tmp_path) -> None:
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
    window = WorkbenchWindow(
        runner=runner,
        manager=manager,
        settings=AppSettings(),
        layouts=LayoutStore(tmp_path / "layouts.json"),
        log_bus=LogBus(),
    )
    try:
        window.show()
        page = window._open_activity("compare")
        assert isinstance(page, ComparePage)
        page.compare()
        assert "Load both snapshots" in page.status_label.text()
        assert page.result is None
    finally:
        window.shutdown()
        manager.shutdown()
        runner.stop()
        window.close()
        window.deleteLater()
        qapp.processEvents()
