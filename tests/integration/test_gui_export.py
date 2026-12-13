"""The export editor downloads a bounded snapshot and writes it."""

from __future__ import annotations

import json
from pathlib import Path

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.exporters import load_snapshot_file
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages.address_space_page import AddressSpacePage
from opcua_workbench.gui.pages.export_page import ExportPage
from opcua_workbench.gui.pages.sessions_page import SessionsPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus

from .gui_support import (
    free_port,
    pump_until,
    start_demo_server_process,
    stop_demo_server_process,
)


def test_download_and_export_through_the_window(qapp, tmp_path) -> None:
    port = free_port()
    process = start_demo_server_process(port)
    runner = AsyncRunner()
    window = None
    manager = None
    try:
        runner.start()
        manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=AppSettings(),
            layouts=LayoutStore(tmp_path / "layouts.json"),
            log_bus=LogBus(),
        )
        window.show()
        qapp.processEvents()

        sessions = window._open_activity("sessions")
        assert isinstance(sessions, SessionsPage)
        sessions.endpoint_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        sessions.connect_button.click()
        assert pump_until(qapp, lambda: manager.active is not None and manager.active.is_connected, 60)

        address = window.page("address_space")
        assert isinstance(address, AddressSpacePage)
        address.export_button.click()

        page = window.export_page
        assert isinstance(page, ExportPage)
        assert window.editor_grid.has_editor(window._tool_key("export"))
        assert page.start_edit.text() == "i=85"

        page.values_check.setChecked(True)
        page.descriptions_check.setChecked(True)
        assert "values" in page.options.active_summary()
        page.max_nodes_spin.setValue(20_000)
        page.download()
        assert pump_until(qapp, lambda: page.space is not None, 120), page.status_label.text()

        space = page.space
        assert space is not None
        assert space.node_count > 3
        assert space.limits_hit is False
        assert "node(s)" in page.status_label.text()
        assert "descriptions were read" in page.coverage_label.text().lower()

        names = {record.display_name for record in space.nodes.values()}
        assert {"Line1", "Temperature"} <= names

        target = tmp_path / "space.json"
        page.export_to(target)
        assert pump_until(qapp, lambda: "Wrote" in page.status_label.text(), 60), page.status_label.text()
        payload = json.loads(Path(target).read_text(encoding="utf-8"))
        assert payload["format"] == "opcua-workbench-address-space"
        assert payload["summary"]["nodes"] == space.node_count
        assert payload["summary"]["descriptions_included"] is True

        # The same snapshot can be written as NodeSet2 and read back.
        nodeset = tmp_path / "space.xml"
        page.export_to(nodeset)
        assert pump_until(qapp, lambda: nodeset.exists(), 60), page.status_label.text()
        assert pump_until(qapp, lambda: "space.xml" in page.status_label.text(), 60)
        loaded = load_snapshot_file(nodeset)
        assert set(loaded.nodes) == set(space.nodes)

        sessions.disconnect_button.click()
        assert pump_until(qapp, lambda: not manager.active.is_connected, 30)
    finally:
        if window is not None:
            window.shutdown()
        if manager is not None:
            manager.shutdown()
        runner.stop()
        if window is not None:
            window.close()
            window.deleteLater()
        qapp.processEvents()
        output = stop_demo_server_process(process)
        assert "Traceback" not in output, output
