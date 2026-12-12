"""The command registry: stable ids, normalized chords, honest conflict reports.

The palette, the menus and the conflict report all read this registry, so the
rules it enforces (normalization, conflicts, find, trigger gating) are the
product's rules — verified here without Qt.
"""

from __future__ import annotations

import pytest

from opcua_workbench.shortcuts import (
    CATEGORIES,
    STANDARD_COMMANDS,
    CommandRegistry,
    CommandSpec,
    normalize_key,
    standard_registry,
)


# -- normalization ------------------------------------------------------------
def test_normalize_key_is_order_and_case_insensitive() -> None:
    assert normalize_key("Ctrl+Shift+Tab") == normalize_key("shift+CTRL+tab")
    assert normalize_key(" ctrl + t ") == "ctrl+t"
    assert normalize_key("") == ""


def test_normalize_key_maps_modifier_aliases() -> None:
    for spelling in ("ctrl", "control", "cmd", "super", "meta"):
        assert normalize_key(f"{spelling}+P") == "ctrl+p"
    for spelling in ("alt", "option", "opt"):
        assert normalize_key(f"{spelling}+X") == "alt+x"
    assert normalize_key("\u21e7+K") == "shift+k"


def test_normalize_key_orders_modifiers() -> None:
    assert normalize_key("shift+alt+ctrl+Z") == "ctrl+alt+shift+z"


# -- the shipped keymap --------------------------------------------------------
def test_standard_registry_has_no_conflicts() -> None:
    # The shipped keymap must be conflict-free; a regression here is a bug,
    # and the window reports (never fixes) anything conflicts() returns.
    assert standard_registry().conflicts() == []


def test_standard_command_ids_are_unique_and_categorised() -> None:
    ids = [spec.command_id for spec in STANDARD_COMMANDS]
    assert len(ids) == len(set(ids))
    for spec in STANDARD_COMMANDS:
        assert spec.category in CATEGORIES
        assert spec.title


def test_every_standard_command_is_bindable() -> None:
    registry = standard_registry()
    calls: list[str] = []
    for spec in STANDARD_COMMANDS:
        # Toggle commands receive the new checked state; others take no argument.
        registry.bind(spec.command_id, lambda *args, cid=spec.command_id: calls.append(cid))
    for spec in STANDARD_COMMANDS:
        assert registry.trigger(spec.command_id) is True
    assert len(calls) == len(STANDARD_COMMANDS)


def test_palette_shortcut_is_registered() -> None:
    command = standard_registry().get("window.palette")
    assert command is not None
    assert normalize_key(command.spec.shortcut) == "ctrl+shift+p"


# -- registry behaviour ---------------------------------------------------------
def _spec(command_id: str, title: str, shortcut: str = "", **kwargs) -> CommandSpec:
    return CommandSpec(command_id=command_id, title=title, category="View", shortcut=shortcut, **kwargs)


def test_bind_unknown_id_raises() -> None:
    registry = CommandRegistry()
    with pytest.raises(KeyError):
        registry.bind("nope", lambda: None)


def test_trigger_gating_unknown_unbound_disabled() -> None:
    registry = CommandRegistry([_spec("a", "A"), _spec("b", "B")])
    assert registry.trigger("missing") is False
    assert registry.trigger("a") is False  # bound to nothing yet
    registry.bind("a", lambda: None)
    assert registry.trigger("a") is True
    registry.set_enabled("a", False)
    assert registry.trigger("a") is False


def test_register_replaces_by_id_and_drops_stale_binding() -> None:
    registry = CommandRegistry([_spec("a", "A")])
    calls: list[str] = []
    registry.bind("a", lambda: calls.append("old"))
    registry.register(_spec("a", "A2"))
    assert registry.get("a").spec.title == "A2"
    assert registry.trigger("a") is False  # the binding did not survive the replace


def test_conflicts_reports_shared_chords_without_fixing_them() -> None:
    registry = CommandRegistry(
        [
            _spec("a", "A", "Ctrl+Shift+P"),
            _spec("b", "B", "shift+ctrl+p"),  # same chord, different spelling
            _spec("c", "C", "Ctrl+Q"),
        ]
    )
    conflicts = registry.conflicts()
    assert conflicts == [("ctrl+shift+p", ["a", "b"])]
    # Reporting changes nothing: both commands are still there and triggerable.
    assert registry.get("a") is not None and registry.get("b") is not None


def test_find_requires_every_word() -> None:
    registry = standard_registry()
    hits = registry.find("split right")
    assert [command.spec.command_id for command in hits] == ["editor.split"]
    assert registry.find("theme dark") == [
        command for command in registry.find("dark") if "theme" in command.spec.command_id
    ]
    assert registry.find("split nonexistent") == []
    assert len(registry.find("")) == len(STANDARD_COMMANDS)
    assert len(registry.find("   ")) == len(STANDARD_COMMANDS)


def test_find_matches_id_category_and_shortcut() -> None:
    registry = standard_registry()
    assert any(c.spec.command_id == "editor.split" for c in registry.find("ctrl+\\"))
    assert any(c.spec.command_id == "session.new" for c in registry.find("session"))


def test_commands_sorted_by_category_then_title() -> None:
    registry = CommandRegistry(
        [_spec("z", "Zebra", "Ctrl+Z"), _spec("a", "Apple"), _spec("m", "Mango")]
    )
    titles = [command.spec.title for command in registry.commands()]
    assert titles == ["Apple", "Mango", "Zebra"]


def test_toggle_command_flips_checked_and_passes_state() -> None:
    registry = CommandRegistry([_spec("sw", "Switch", checkable=True, toggle=True)])
    seen: list[bool] = []
    registry.bind("sw", lambda checked: seen.append(checked))
    assert registry.trigger("sw") is True
    assert registry.trigger("sw") is True
    assert seen == [True, False]
    assert registry.get("sw").checked is False


def test_set_checked_tracks_state() -> None:
    registry = standard_registry()
    registry.set_checked("window.theme.dark", True)
    assert registry.get("window.theme.dark").checked is True
    assert registry.get("window.theme.light").checked is False
