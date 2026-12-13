"""Keyboard navigation: page jumps, the F6 area cycle, and the shipped keymap.

The keyboard is the operator's fastest path through the workbench, so these
tests pin the contract the keys make: every page has a number key, F6 walks
the areas, the palette and the menus describe the same commands the bar offers,
and the shipped keymap reports **no** conflicts — a collision is a bug to fix,
never a state to ship.
"""

from __future__ import annotations

import pytest

from opcua_workbench.config import AppSettings
from opcua_workbench.shortcuts import STANDARD_COMMANDS, normalize_key, page_jump_specs, standard_registry

from .gui_support import close_window, make_window

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# The registry itself (no window needed)
# ---------------------------------------------------------------------------


def test_the_shipped_keymap_reports_no_conflicts_without_a_window() -> None:
    registry = standard_registry()
    assert registry.conflicts() == []


def test_page_jump_specs_use_alt_digits_and_stop_at_nine() -> None:
    pages = [(f"p{i}", f"Page {i}") for i in range(12)]
    specs = page_jump_specs(pages)
    assert [spec.shortcut for spec in specs] == [f"Alt+{n}" for n in range(1, 10)]
    assert [spec.command_id for spec in specs] == [f"view.page.jump.p{i}" for i in range(9)]
    # The palette entry names the page it jumps to.
    assert specs[2].title == "Go to page 3: Page 2"
    assert all(spec.category == "View" for spec in specs)


def test_normalize_key_compares_the_same_chord_spelled_differently() -> None:
    assert normalize_key("Ctrl+Shift+P") == normalize_key("shift+control+p")
    assert normalize_key("Alt+1") == normalize_key("opt+1")
    assert normalize_key("") == ""


# ---------------------------------------------------------------------------
# The window's registry: page jumps + F6
# ---------------------------------------------------------------------------


def test_every_page_has_a_bound_jump_command_and_the_bar_shows_it(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        page_ids = list(window._page_buttons)
        # The first nine pages get Alt+1..9; the rest stay reachable by bar/menu.
        for index, page_id in enumerate(page_ids):
            command = window.commands.get(f"view.page.jump.{page_id}")
            if index < 9:
                assert command is not None, page_id
                assert command.handler is not None, f"{page_id} jump was never bound"
                assert command.spec.shortcut == f"Alt+{index + 1}"
            else:
                assert command is None
        # The View menu's page rows carry the same shortcut the registry holds.
        assert window._page_jump_actions["connection"].shortcut().toString() == "Alt+1"
        # Write & call is the seventh session page (Alt+7); Sequences is the
        # ninth and takes the last number key. Export and Recording now sit
        # beyond Alt+9: they keep a plain View-menu row and an activity-bar
        # button, but no Alt+N command.
        assert window._page_jump_actions["write"].shortcut().toString() == "Alt+7"
        assert window._page_jump_actions["sequences"].shortcut().toString() == "Alt+9"
        assert window.commands.get("view.page.jump.export") is None
        assert "export" not in window._page_jump_actions  # keeps a plain menu row
        assert window.commands.get("view.page.jump.recording") is None
        assert "recording" not in window._page_jump_actions  # keeps a plain menu row
    finally:
        close_window(window)


def test_a_jump_command_shows_its_page(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        assert window.commands.trigger("view.page.jump.browser") is True
        assert window.current_page_id() == "browser"
        assert window._page_buttons["browser"].isChecked()
        # The pages beyond Alt+9 (Export, Recording, Compare, Logs) have no jump
        # command, and are still reachable through the bar, the View menu and
        # Ctrl+PgUp/PgDn.
        assert window.commands.get("view.page.jump.logs") is None
        window._show_page("logs")
        assert window.current_page_id() == "logs"
        # An unknown id is refused, not swallowed.
        assert window.commands.trigger("view.page.jump.nope") is False
    finally:
        close_window(window)


def test_f6_cycles_bar_editors_and_docks(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        window._page_buttons["connection"].setFocus()
        qapp.processEvents()

        def area_of(widget) -> str:
            if widget is None:
                return "none"
            if window._activity_bar.isAncestorOf(widget):
                return "bar"
            if window.editor_grid.isAncestorOf(widget):
                return "grid"
            if window.inspector_dock.isAncestorOf(widget):
                return "inspector"
            if window.log_dock.isAncestorOf(widget):
                return "log"
            return "other"

        seen: list[str] = []
        for _ in range(4):
            window._focus_next_area()
            qapp.processEvents()
            seen.append(area_of(window.focusWidget()))
        # From the bar: editors, then the two docks, then back to the bar.
        assert seen == ["grid", "inspector", "log", "bar"]

        # A hidden dock is skipped, never landed on.
        window.log_dock.hide()
        window._page_buttons["connection"].setFocus()
        qapp.processEvents()
        cycle = []
        for _ in range(3):
            window._focus_next_area()
            qapp.processEvents()
            cycle.append(area_of(window.focusWidget()))
        assert "log" not in cycle
    finally:
        close_window(window)


def test_the_registry_sees_every_command_the_menus_offer(qapp, tmp_path, monkeypatch) -> None:
    """The palette, the menus and the conflict report read one registry."""
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        for spec in STANDARD_COMMANDS:
            command = window.commands.get(spec.command_id)
            assert command is not None, spec.command_id
            assert command.handler is not None, f"{spec.command_id} was never bound"
        for page_id in window._page_buttons:
            command = window.commands.get(f"view.page.jump.{page_id}")
            if command is not None:
                assert command.handler is not None
        # The shipped keymap, page jumps included, is conflict-free.
        assert window.commands.conflicts() == []
        # The palette finds a jump by its page name.
        found = [command.spec.command_id for command in window.commands.find("address space")]
        assert "view.page.jump.browser" in found
    finally:
        close_window(window)
