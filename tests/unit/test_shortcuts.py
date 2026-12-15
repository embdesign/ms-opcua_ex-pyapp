"""The command registry and its shortcut report."""

from __future__ import annotations

import pytest

from opcua_workbench.errors import ConfigurationError
from opcua_workbench.shortcuts import GOTO_PREFIX, CommandRegistry, CommandSpec, standard_registry


def test_the_shipped_keymap_has_no_conflicts() -> None:
    assert standard_registry().conflicts() == ()


def test_ids_are_unique_and_keys_are_unique() -> None:
    registry = standard_registry()
    assert len(registry.ids()) == len(set(registry.ids()))
    keys = [spec.key for spec in registry.commands() if spec.key]
    assert len(keys) == len(set(keys))


def test_a_duplicate_id_is_refused_by_name() -> None:
    with pytest.raises(ConfigurationError, match="Duplicate command id"):
        CommandRegistry(
            (CommandSpec("a", "A", "X"), CommandSpec("a", "A again", "X"))
        )


def test_an_unknown_command_is_refused_by_name() -> None:
    with pytest.raises(ConfigurationError, match="'nope' is not a command"):
        standard_registry().command("nope")


def test_search_matches_id_title_and_category() -> None:
    registry = standard_registry()
    assert [spec.id for spec in registry.search("palette")] == ["help.command_palette"]
    assert [spec.id for spec in registry.search("help.")] != []
    assert [spec.id for spec in registry.search("go to settings")] == [f"{GOTO_PREFIX}settings"]
    assert registry.search("") == registry.commands()


def test_every_shipped_activity_has_a_goto_command() -> None:
    ids = set(standard_registry().ids())
    for activity in (
        "sessions",
        "address_space",
        "write",
        "nodes",
        "compare",
        "recordings",
        "sequences",
        "settings",
    ):
        assert f"{GOTO_PREFIX}{activity}" in ids


def test_conflicts_reports_a_shared_chord_without_dropping_a_command() -> None:
    registry = CommandRegistry(
        (
            CommandSpec("one", "One", "X", "Ctrl+K"),
            CommandSpec("two", "Two", "X", "Ctrl+K"),
            CommandSpec("three", "Three", "X", "Ctrl+J"),
        )
    )
    assert registry.conflicts() == (("Ctrl+K", "one", "two"),)
    # Both commands stay reachable; the report only names the clash.
    assert registry.command("one").key == "Ctrl+K"
    assert registry.command("two").key == "Ctrl+K"
    assert len(registry.commands()) == 3


def test_the_key_map_names_every_bound_command_once() -> None:
    mapping = standard_registry().key_map()
    assert mapping["help.command_palette"] == "Ctrl+Shift+P"
    assert set(mapping) <= set(standard_registry().ids())
