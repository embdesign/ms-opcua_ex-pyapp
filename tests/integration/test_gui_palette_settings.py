"""The command palette and the settings editor, driven through the registries.

The palette and the menus both consume ``window.commands``; the settings dialog
renders ``settings_registry.SETTINGS``. These tests pin that the two surfaces
describe the same commands, that a shortcut conflict is *reported* not fixed,
that the settings editor validates and persists honestly, and that opening
either window performs no device activity.
"""

from __future__ import annotations

from opcua_workbench.config import AppSettings
from opcua_workbench.settings_registry import SETTINGS_BY_KEY
from opcua_workbench.shortcuts import STANDARD_COMMANDS, CommandSpec

from .gui_support import close_window, make_window

# ---------------------------------------------------------------------------
# Command palette
# ---------------------------------------------------------------------------


def test_every_command_has_a_live_handler_after_the_menus_build(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        for spec in STANDARD_COMMANDS:
            command = window.commands.get(spec.command_id)
            assert command is not None, spec.command_id
            assert command.handler is not None, f"{spec.command_id} was never bound"
    finally:
        close_window(window)


def test_the_shipped_keymap_reports_no_conflicts(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        assert window.commands.conflicts() == []
    finally:
        close_window(window)


def test_a_conflict_is_reported_and_never_rewritten(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        # Give two commands the same chord; the window must keep both and say so.
        window.commands.register(CommandSpec("dupe.a", "Dupe A", "Window", "Ctrl+Shift+P"))
        window.commands.bind("dupe.a", lambda: None)
        conflicts = window.commands.conflicts()
        assert any(chord == "ctrl+shift+p" for chord, _ in conflicts)
        window._report_shortcut_conflicts()
        assert "conflict" in window.status_message.text().lower()
        # Reporting changed nothing: both commands are still registered.
        assert window.commands.get("dupe.a") is not None
        assert window.commands.get("window.palette") is not None
    finally:
        close_window(window)


def test_the_palette_filters_and_triggers_through_the_registry(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        calls: list[str] = []
        window.commands.register(CommandSpec("test.spy", "Spy command", "Window"))
        window.commands.bind("test.spy", lambda: calls.append("spy"))

        window._show_command_palette()
        palette = window._command_palette
        assert palette is not None

        palette.search_edit.setText("spy")
        assert palette.list_widget.count() == 1
        assert palette.list_widget.item(0).text().startswith("Window:")

        palette.list_widget.setCurrentRow(0)
        palette._accept_selection()
        assert calls == ["spy"]  # ran through registry.trigger, not a direct call
    finally:
        close_window(window)


def test_the_palette_only_lists_enabled_commands(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window._show_command_palette()
        palette = window._command_palette
        palette.search_edit.setText("split editor")
        before = palette.list_widget.count()
        assert before >= 1
        window.commands.set_enabled("editor.split", False)
        palette.search_edit.setText("split editor ")  # re-run the filter
        assert palette.list_widget.count() == before - 1
    finally:
        close_window(window)


def test_the_palette_toggles_a_switch_command(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        seen: list[bool] = []
        window.commands.register(
            CommandSpec("test.switch", "Test switch", "Window", checkable=True, toggle=True)
        )
        window.commands.bind("test.switch", lambda checked: seen.append(checked))
        window._show_command_palette()
        palette = window._command_palette
        palette.search_edit.setText("test switch")
        palette.list_widget.setCurrentRow(0)
        palette._accept_selection()
        palette.search_edit.setText("test switch ")
        palette.list_widget.setCurrentRow(0)
        palette._accept_selection()
        assert seen == [True, False]
    finally:
        close_window(window)


def test_opening_the_palette_touches_no_device(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window._show_command_palette()
        window._show_command_palette()  # reuses the open palette
        assert window.service.is_connected is False
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Settings dialog
# ---------------------------------------------------------------------------


def test_the_dialog_renders_every_registry_key(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window._show_settings()
        dialog = window._settings_dialog
        assert dialog is not None
        assert set(dialog._rows) == set(SETTINGS_BY_KEY)
    finally:
        close_window(window)


def test_managed_settings_are_read_only_rows(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window._show_settings()
        dialog = window._settings_dialog
        for key in ("recent_endpoints", "profiles"):
            row = dialog._rows[key]
            assert row.widget is None  # no editable field
            assert row.value_label is not None  # a note naming the value instead
    finally:
        close_window(window)


def test_applying_a_theme_persists_and_reapplies(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window._show_settings()
        dialog = window._settings_dialog
        row = dialog._rows["theme"]
        row.widget.setCurrentText("dark")
        assert dialog._apply() is True
        assert window._settings.theme == "dark"
        # The Appearance menu follows the applied theme.
        checked = [a.text().lower() for a in window._theme_actions.actions() if a.isChecked()]
        assert checked == ["dark"]
        # And it is on disk.
        assert AppSettings.load().theme == "dark"
    finally:
        close_window(window)


def test_an_invalid_endpoint_is_refused_and_nothing_is_written(qapp, tmp_path, monkeypatch) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window._settings.last_endpoint = "opc.tcp://keep.me:4840"
        saves: list[bool] = []
        original_save = AppSettings.save

        def recording_save(self, *args, **kwargs):
            saves.append(True)
            return original_save(self, *args, **kwargs)

        monkeypatch.setattr(AppSettings, "save", recording_save)

        window._show_settings()
        dialog = window._settings_dialog
        dialog._rows["last_endpoint"].widget.setText("http://not-opcua")
        assert dialog._apply() is False
        assert "Not saved" in dialog.status_label.text()
        assert window._settings.last_endpoint == "opc.tcp://keep.me:4840"
        assert not saves  # a rejected value never reaches disk
    finally:
        close_window(window)


def test_applying_no_change_says_so_and_writes_nothing(qapp, tmp_path, monkeypatch) -> None:
    window = make_window(qapp, tmp_path)
    try:
        saves: list[bool] = []
        original_save = AppSettings.save

        def recording_save(self, *args, **kwargs):
            saves.append(True)
            return original_save(self, *args, **kwargs)

        monkeypatch.setattr(AppSettings, "save", recording_save)
        window._show_settings()
        dialog = window._settings_dialog
        assert dialog._apply() is True
        assert "No setting changed" in dialog.status_label.text()
        assert not saves
    finally:
        close_window(window)


def test_the_settings_filter_hides_non_matching_rows(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window._show_settings()
        dialog = window._settings_dialog
        dialog.search_edit.setText("appearance")
        assert dialog._rows["theme"].container.isVisibleTo(dialog)
        assert not dialog._rows["log_level"].container.isVisibleTo(dialog)
    finally:
        close_window(window)


def test_opening_the_dialog_touches_no_device(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        window._show_settings()
        assert window.service.is_connected is False
    finally:
        close_window(window)
