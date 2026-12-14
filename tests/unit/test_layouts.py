"""Unit tests for the named-layouts document (pure: no Qt, no network).

The honesty rules under test: a corrupt file yields the default document plus an
explicit problem, a newer document is refused, bad entries are dropped and named,
the saved set is bounded, and stale panel entries are pruned rather than applied.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from opcua_workbench import layouts
from opcua_workbench.defaults import MAX_LAYOUT_NAME_LENGTH, MAX_NAMED_LAYOUTS
from opcua_workbench.layouts import (
    LAYOUTS_FIRST_VERSION,
    LAYOUTS_FORMAT,
    LAYOUTS_VERSION,
    LayoutDocument,
    LayoutError,
    LayoutStore,
    NamedLayout,
    PanelState,
    PaneState,
    parse_document,
    sanitize_name,
    save_document,
)


def _b64(payload: bytes = b"qt-state") -> str:
    return base64.b64encode(payload).decode("ascii")


def _layout(name: str, **kwargs) -> NamedLayout:
    return NamedLayout(
        name=name,
        state=kwargs.get("state", _b64(f"state:{name}".encode())),
        window_geometry=kwargs.get("window_geometry", _b64(b"geometry")),
        panels=kwargs.get("panels", [PanelState("inspector", True, False), PanelState("log", True, False)]),
        panes=kwargs.get("panes"),
    )


# ---------------------------------------------------------------------------
# Document round-trip
# ---------------------------------------------------------------------------


def test_document_round_trips_through_disk(tmp_path: Path) -> None:
    target = tmp_path / "layouts.json"
    document = LayoutDocument(layouts=[_layout("Default"), _layout("Monitoring")])
    save_document(document, target)

    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["format"] == LAYOUTS_FORMAT
    assert data["version"] == LAYOUTS_VERSION

    restored = parse_document(data)
    assert restored.names() == ["Default", "Monitoring"]
    first = restored.get("Monitoring")
    assert first is not None
    assert first.state == _b64(b"state:Monitoring")
    assert [panel.panel_id for panel in first.panels] == ["inspector", "log"]
    assert first.panels[0].visible is True


def test_writer_is_atomic_and_leaves_no_temp_file(tmp_path: Path) -> None:
    target = tmp_path / "layouts.json"
    save_document(LayoutDocument(layouts=[_layout("One")]), target)
    assert list(tmp_path.glob("*.tmp")) == []
    assert target.exists()


def test_saving_a_second_time_replaces_the_document(tmp_path: Path) -> None:
    target = tmp_path / "layouts.json"
    save_document(LayoutDocument(layouts=[_layout("One"), _layout("Two")]), target)
    save_document(LayoutDocument(layouts=[_layout("Three")]), target)
    assert parse_document(json.loads(target.read_text(encoding="utf-8"))).names() == ["Three"]


# ---------------------------------------------------------------------------
# Version handling
# ---------------------------------------------------------------------------


def test_a_newer_version_is_refused_as_a_newer_build() -> None:
    with pytest.raises(LayoutError) as excinfo:
        parse_document({"format": LAYOUTS_FORMAT, "version": LAYOUTS_VERSION + 1, "layouts": []})
    assert "newer build" in str(excinfo.value)


def test_a_newer_version_never_loads_even_with_valid_entries(tmp_path: Path) -> None:
    target = tmp_path / "layouts.json"
    target.write_text(
        json.dumps(
            {
                "format": LAYOUTS_FORMAT,
                "version": LAYOUTS_VERSION + 5,
                "layouts": [{"name": "Future", "state": _b64()}],
            }
        ),
        encoding="utf-8",
    )
    store = LayoutStore(target)
    document = store.load()
    assert document.layouts == []
    assert document.problems
    assert any("newer build" in problem for problem in document.problems)


def test_a_version_1_document_still_loads_without_panes() -> None:
    """Migration: the pane state arrived in version 2; a v1 file is not corrupt."""
    document = parse_document(
        {
            "format": LAYOUTS_FORMAT,
            "version": 1,
            "layouts": [{"name": "Old", "state": _b64(), "panels": [{"panel_id": "inspector"}]}],
        }
    )
    layout = document.get("Old")
    assert layout is not None
    assert layout.panes is None  # a v1 layout simply carries no pane state
    assert document.problems == []


def test_a_version_below_the_supported_floor_is_refused() -> None:
    with pytest.raises(LayoutError) as excinfo:
        parse_document({"format": LAYOUTS_FORMAT, "version": LAYOUTS_FIRST_VERSION - 1, "layouts": []})
    assert "no longer reads" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Pane state (the editor-grid arrangement)
# ---------------------------------------------------------------------------


def test_pane_state_round_trips() -> None:
    layout = _layout("Split", panes=PaneState(orientation="vertical", sizes=[640, 480]))
    restored = parse_document({"layouts": [layout.to_dict()]}).get("Split")
    assert restored is not None
    assert restored.panes is not None
    assert restored.panes.orientation == "vertical"
    assert restored.panes.sizes == [640, 480]


def test_pane_state_repairs_usable_nonsense() -> None:
    layout = NamedLayout.from_dict(
        {"name": "Repaired", "panes": {"orientation": "DIAGONAL", "sizes": [300, -5, "x", 200, 0]}}
    )
    assert layout.panes is not None
    assert layout.panes.orientation == "horizontal"  # unknown falls back, never invented
    assert layout.panes.sizes == [300, 200]  # only positive integers survive


def test_an_unusable_pane_entry_is_reported_not_silently_dropped() -> None:
    problems: list[str] = []
    layout = NamedLayout.from_dict({"name": "Broken", "panes": "not-an-object"}, problems)
    assert layout.panes is None
    assert any("pane arrangement" in problem for problem in problems)


def test_a_layout_without_panes_saves_as_null_and_loads_as_none(tmp_path: Path) -> None:
    target = tmp_path / "layouts.json"
    save_document(LayoutDocument(layouts=[_layout("NoPanes")]), target)
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["layouts"][0]["panes"] is None
    assert parse_document(data).get("NoPanes").panes is None


def test_a_foreign_format_is_refused() -> None:
    with pytest.raises(LayoutError):
        parse_document({"format": "opcua-workbench-project", "version": 1, "layouts": []})


def test_a_missing_version_is_treated_as_the_current_one() -> None:
    document = parse_document({"format": LAYOUTS_FORMAT, "layouts": [{"name": "A", "state": _b64()}]})
    assert document.names() == ["A"]


def test_a_non_numeric_version_is_refused() -> None:
    with pytest.raises(LayoutError):
        parse_document({"format": LAYOUTS_FORMAT, "version": "banana", "layouts": []})


def test_a_non_object_document_is_refused() -> None:
    with pytest.raises(LayoutError):
        parse_document(["not", "an", "object"])


def test_a_missing_layouts_list_is_refused() -> None:
    with pytest.raises(LayoutError):
        parse_document({"format": LAYOUTS_FORMAT, "version": 1, "layouts": "nope"})


# ---------------------------------------------------------------------------
# Entry-level repair
# ---------------------------------------------------------------------------


def test_an_entry_without_a_name_is_dropped_and_named() -> None:
    document = parse_document(
        {"format": LAYOUTS_FORMAT, "version": 1, "layouts": [{"state": _b64()}, {"name": "Good", "state": _b64()}]}
    )
    assert document.names() == ["Good"]
    assert any("no name" in problem for problem in document.problems)


def test_a_non_object_entry_is_dropped_and_named() -> None:
    document = parse_document({"format": LAYOUTS_FORMAT, "version": 1, "layouts": ["junk", {"name": "Good"}]})
    assert document.names() == ["Good"]
    assert any("not an object" in problem for problem in document.problems)


def test_an_unusable_state_blob_is_dropped_and_named() -> None:
    document = parse_document(
        {
            "format": LAYOUTS_FORMAT,
            "version": 1,
            "layouts": [{"name": "Broken", "state": "not base64 !!!", "window_geometry": _b64()}],
        }
    )
    layout = document.get("Broken")
    assert layout is not None
    assert layout.state == ""  # the unusable blob is gone
    assert layout.window_geometry == _b64()  # the usable one stays
    assert any("dock state" in problem for problem in document.problems)


def test_an_oversized_state_blob_is_dropped() -> None:
    huge = "A" * 300_000
    document = parse_document(
        {"format": LAYOUTS_FORMAT, "version": 1, "layouts": [{"name": "Huge", "state": huge}]}
    )
    assert document.get("Huge").state == ""
    assert any("dock state" in problem for problem in document.problems)


def test_unknown_keys_are_filtered_not_injected() -> None:
    document = parse_document(
        {
            "format": LAYOUTS_FORMAT,
            "version": 1,
            "layouts": [{"name": "A", "state": _b64(), "password": "hunter2", "evil": {"a": 1}}],
        }
    )
    layout = document.get("A")
    assert not hasattr(layout, "password")
    assert not hasattr(layout, "evil")
    assert layout.state == _b64()


def test_a_malformed_panels_list_is_ignored_not_fatal() -> None:
    document = parse_document(
        {
            "format": LAYOUTS_FORMAT,
            "version": 1,
            "layouts": [{"name": "A", "state": _b64(), "panels": "not a list"}],
        }
    )
    assert document.get("A").panels == []


def test_a_panel_without_an_id_is_dropped() -> None:
    document = parse_document(
        {
            "format": LAYOUTS_FORMAT,
            "version": 1,
            "layouts": [
                {
                    "name": "A",
                    "state": _b64(),
                    "panels": [{"panel_id": ""}, {"panel_id": "inspector", "visible": False}],
                }
            ],
        }
    )
    assert [panel.panel_id for panel in document.get("A").panels] == ["inspector"]


# ---------------------------------------------------------------------------
# Store behaviour
# ---------------------------------------------------------------------------


def test_a_missing_file_yields_the_default_document_silently(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "absent.json")
    document = store.load()
    assert document.layouts == []
    assert document.problems == []  # nothing existed: nothing to report


def test_a_corrupt_file_yields_the_default_document_with_a_problem(tmp_path: Path) -> None:
    target = tmp_path / "layouts.json"
    target.write_text("{ this is not json", encoding="utf-8")
    store = LayoutStore(target)
    document = store.load()
    assert document.layouts == []
    assert document.problems
    assert any("not valid JSON" in problem for problem in document.problems)


def test_an_unreadable_file_reports_a_problem(tmp_path: Path) -> None:
    target = tmp_path / "layouts.json"
    target.mkdir()  # a directory where a file is expected -> OSError on read
    store = LayoutStore(target)
    document = store.load()
    assert document.layouts == []
    assert any("could not be read" in problem for problem in document.problems)


def test_the_store_reloads_from_disk(tmp_path: Path) -> None:
    target = tmp_path / "layouts.json"
    store = LayoutStore(target)
    store.put(_layout("One"))
    store.save()

    other = LayoutStore(target)
    assert other.names() == ["One"]


def test_put_replaces_an_existing_layout_by_name(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    store.put(_layout("Mine", state=_b64(b"first")))
    store.put(_layout("Mine", state=_b64(b"second")))
    assert store.names() == ["Mine"]
    assert store.get("Mine").state == _b64(b"second")


def test_put_stamps_the_update_time(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    store.put(_layout("Stamped"))
    assert store.get("Stamped").updated_at


def test_put_needs_a_name(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    assert store.put(_layout("   ")) is not None
    assert store.names() == []


def test_put_evicts_the_oldest_layout_and_reports_it(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    for index in range(MAX_NAMED_LAYOUTS):
        assert store.put(_layout(f"L{index}")) is None
    message = store.put(_layout("Extra"))
    assert message is not None
    assert "L0" in message
    assert store.names() == [f"L{index}" for index in range(1, MAX_NAMED_LAYOUTS)] + ["Extra"]
    assert any("L0" in problem for problem in store.document.problems)


def test_re_saving_an_existing_layout_does_not_evict(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    for index in range(MAX_NAMED_LAYOUTS):
        store.put(_layout(f"L{index}"))
    assert store.put(_layout(f"L{MAX_NAMED_LAYOUTS - 1}")) is None
    assert len(store.names()) == MAX_NAMED_LAYOUTS


def test_removing_an_unknown_layout_reports_false(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    assert store.remove("Nope") is False


def test_remove_drops_one_layout(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    store.put(_layout("Keep"))
    store.put(_layout("Drop"))
    assert store.remove("Drop") is True
    assert store.names() == ["Keep"]


def test_prune_drops_panels_the_window_no_longer_has(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    store.put(_layout("Old", panels=[PanelState("inspector"), PanelState("removed_panel")]))
    dropped = store.prune({"inspector", "log"})
    assert dropped == ["Old/removed_panel"]
    assert [panel.panel_id for panel in store.get("Old").panels] == ["inspector"]


def test_prune_keeps_every_panel_the_window_still_has(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    store.put(_layout("Current"))
    assert store.prune({"inspector", "log"}) == []
    assert len(store.get("Current").panels) == 2


# ---------------------------------------------------------------------------
# Names and secrets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  My   layout  ", "My layout"),
        ("Tab\tseparated\nname", "Tab separated name"),
        ("", ""),
        ("   ", ""),
        ("é", "é"),
    ],
)
def test_sanitize_name_normalises_whitespace(raw: str, expected: str) -> None:
    assert sanitize_name(raw) == expected


def test_sanitize_name_bounds_the_length() -> None:
    assert len(sanitize_name("x" * 500)) == MAX_LAYOUT_NAME_LENGTH


def test_a_secret_looking_key_is_refused_before_writing(tmp_path: Path) -> None:
    # The document dataclasses have no field for a secret; assert_no_secrets is
    # the second net for a payload assembled by hand (mirrors project.py).
    from opcua_workbench.config import assert_no_secrets

    with pytest.raises(ValueError):
        assert_no_secrets({"layouts": [{"name": "A", "password": "x"}]}, context="layouts.json")
    target = tmp_path / "layouts.json"
    save_document(LayoutDocument(layouts=[_layout("A")]), target)  # the honest document still writes
    assert target.exists()


def test_layouts_path_is_machine_local_not_project_relative(monkeypatch, tmp_path: Path) -> None:
    # config_dir() reads XDG_CONFIG_HOME on POSIX and APPDATA on Windows (see
    # config.config_dir), so pin both to one directory — the same pair
    # tests/conftest.py redirects — and the assertion holds on every platform.
    config_home = tmp_path / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    monkeypatch.setenv("APPDATA", str(config_home))
    path = layouts.layouts_path()
    assert path.parent == config_home / "opcua-workbench"
    assert path.name == "layouts.json"
