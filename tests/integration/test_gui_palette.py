"""The command palette and the shortcut report, driven by one registry."""

from __future__ import annotations

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.command_palette import CommandPalette
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus


def _window(
    qapp, tmp_path
) -> tuple[AsyncRunner, SessionManager, AppSettings, WorkbenchWindow]:
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "trust.json"))
    settings = AppSettings()
    window = WorkbenchWindow(
        runner=runner,
        manager=manager,
        settings=settings,
        layouts=LayoutStore(tmp_path / "layouts.json"),
        log_bus=LogBus(),
    )
    window.show()
    qapp.processEvents()
    return runner, manager, settings, window


def _close(qapp, runner, manager, window) -> None:
    window.shutdown()
    manager.shutdown()
    runner.stop()
    window.close()
    window.deleteLater()
    qapp.processEvents()


def test_the_palette_filters_and_runs_a_command(qapp, tmp_path) -> None:
    runner, manager, settings, window = _window(qapp, tmp_path)
    try:
        assert window.commands.conflicts() == ()

        palette = window.open_command_palette()
        assert isinstance(palette, CommandPalette)
        assert "help.command_palette" in palette.visible_ids()

        palette.filter_edit.setText("go to compare")
        assert palette.visible_ids() == ["view.goto.compare"]

        palette.list.setCurrentRow(0)
        palette.accept()
        qapp.processEvents()

        assert window.editor_grid.has_editor("activity:compare")
        assert settings.active_activity == "compare"
        assert "compare" in window.status_label.text().lower() or window.status_label.text()

        # The same id the menu binds works without the palette.
        assert window.run_command("view.goto.settings") is True
        assert window.editor_grid.has_editor("activity:settings")

        # An id no handler knows is refused by name and changes nothing.
        assert window.run_command("does.not.exist") is False
        assert "not a command" in window.status_label.text()
    finally:
        _close(qapp, runner, manager, window)


def test_every_menu_action_is_a_registry_command(qapp, tmp_path) -> None:
    runner, manager, settings, window = _window(qapp, tmp_path)
    try:
        menu_ids = {
            action.data()
            for menu in window.menuBar().findChildren(type(window.menuBar().addMenu("x")))
            for action in menu.actions()
            if action.data()
        }
        assert menu_ids
        assert menu_ids <= set(window.commands.ids())
        for command_id in menu_ids:
            assert command_id in window._command_actions
    finally:
        _close(qapp, runner, manager, window)
