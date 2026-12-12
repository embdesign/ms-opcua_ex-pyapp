"""Machine-local layouts: save/load, unknown dock ids, corrupt-state recovery."""

from __future__ import annotations

import json

import pytest

from opcua_workbench.errors import ConfigurationError
from opcua_workbench.layouts import LAYOUTS_FORMAT, LAYOUTS_VERSION, LayoutStore, clean_layout_name
from opcua_workbench.models import LayoutDocument


def test_save_load_and_delete(tmp_path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    document = LayoutDocument(
        name="wide",
        dock_state={"window_state": "AAAA"},
        editor_state={"active_activity": "address_space"},
        active_activity="address_space",
    )
    assert store.save(document) == []
    loaded = store.get("wide")
    assert loaded is not None
    assert loaded.editor_state["active_activity"] == "address_space"
    assert store.names() == ["wide"]
    assert store.delete("wide")
    assert store.names() == []


def test_unknown_dock_ids_are_dropped_and_reported(tmp_path) -> None:
    store = LayoutStore(tmp_path / "layouts.json")
    document = LayoutDocument(name="default", dock_state={"window_state": "AAAA", "ghost": {"visible": True}})
    dropped = store.save(document, valid_dock_ids=["inspector", "log", "window_state"])
    assert dropped == ["ghost"]
    loaded = store.get("default")
    assert loaded is not None
    assert "ghost" not in loaded.dock_state


def test_corrupt_file_is_quarantined_not_deleted(tmp_path) -> None:
    path = tmp_path / "layouts.json"
    path.write_text("{not json", encoding="utf-8")
    store = LayoutStore(path)
    assert store.load() == {}
    assert not path.exists()
    assert (tmp_path / "layouts.json.bak").read_text(encoding="utf-8") == "{not json"


def test_a_newer_layouts_file_is_quarantined(tmp_path) -> None:
    path = tmp_path / "layouts.json"
    path.write_text(
        json.dumps({"format": LAYOUTS_FORMAT, "version": LAYOUTS_VERSION + 1, "layouts": {}}),
        encoding="utf-8",
    )
    store = LayoutStore(path)
    assert store.load() == {}
    assert (tmp_path / "layouts.json.bak").exists()


def test_a_foreign_document_is_quarantined(tmp_path) -> None:
    path = tmp_path / "layouts.json"
    path.write_text(json.dumps({"format": "other", "version": 1, "layouts": {}}), encoding="utf-8")
    assert LayoutStore(path).load() == {}
    assert (tmp_path / "layouts.json.bak").exists()


def test_reset_removes_every_layout(tmp_path) -> None:
    path = tmp_path / "layouts.json"
    store = LayoutStore(path)
    store.save(LayoutDocument(name="one"))
    store.reset()
    assert store.load() == {}
    store.reset()  # idempotent


@pytest.mark.parametrize("name", ["", "   "])
def test_empty_layout_names_are_refused(name: str) -> None:
    with pytest.raises(ConfigurationError):
        clean_layout_name(name)


def test_overlong_layout_names_are_refused() -> None:
    with pytest.raises(ConfigurationError, match="exceed"):
        clean_layout_name("x" * 200)


def test_layout_names_are_normalised() -> None:
    assert clean_layout_name("  my   layout ") == "my layout"
