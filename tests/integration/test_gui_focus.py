"""F6 focus cycling and the accessible names of the window's regions."""

from __future__ import annotations

from PySide6.QtWidgets import QAbstractItemView, QDockWidget

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.focus import focus_candidates, focus_next
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus


def _window(qapp, tmp_path) -> tuple[AsyncRunner, SessionManager, WorkbenchWindow]:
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
    window.show()
    qapp.processEvents()
    window._open_activity("sessions")
    qapp.processEvents()
    return runner, manager, window


def _close(qapp, runner, manager, window) -> None:
    window.shutdown()
    manager.shutdown()
    runner.stop()
    window.close()
    window.deleteLater()
    qapp.processEvents()


def test_f6_walks_the_visible_regions_and_skips_a_hidden_dock(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        assert "view.focus_cycle" in window.commands.ids()
        assert window.commands.key_map()["view.focus_cycle"] == "F6"
        assert window.commands.key_map()["view.focus_cycle_back"] == "Shift+F6"

        candidates = focus_candidates(window)
        assert len(candidates) >= 3
        assert window.dock_for("inspector") in candidates
        assert window.dock_for("log") in candidates

        # Hiding a dock removes it from the cycle instead of parking focus there.
        window.dock_for("log").setVisible(False)
        qapp.processEvents()
        assert window.dock_for("log") not in focus_candidates(window)

        first = focus_next(window)
        second = focus_next(window)
        assert first is not None and second is not None and first is not second
        back = focus_next(window, reverse=True)
        assert back is first
    finally:
        _close(qapp, runner, manager, window)


def test_the_regions_and_data_views_have_accessible_names(qapp, tmp_path) -> None:
    runner, manager, window = _window(qapp, tmp_path)
    try:
        assert window.activity_bar.accessibleName() == "Activities"
        for dock_id in ("inspector", "log"):
            dock = window.dock_for(dock_id)
            assert isinstance(dock, QDockWidget)
            assert dock.accessibleName().strip()

        buttons = [
            window.activity_bar.widgetForAction(action)
            for action in window._activity_actions.values()
        ]
        names = [button.accessibleName() for button in buttons if button is not None]
        assert names and all(name.strip() for name in names)
        # An operator sees these names and the tooltips: no delivery-phase number.
        assert all("Phase" not in name for name in names)
        tips = [action.toolTip() for action in window._activity_actions.values()]
        assert tips and all(tip.strip() and "Phase" not in tip for tip in tips)

        # A page keeps its data view named even after it is opened.
        page = window._open_activity("address_space")
        qapp.processEvents()
        assert page.view.accessibleName() == "Address space tree"
        assert window.inspector.attributes.accessibleName() == "Node attributes"
        assert window.log_panel.view.accessibleName() == "Log lines"
        # ... and it is a real item view, not a decorated label.
        assert isinstance(page.view, QAbstractItemView)
    finally:
        _close(qapp, runner, manager, window)
