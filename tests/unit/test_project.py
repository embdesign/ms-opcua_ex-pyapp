"""Portable project documents: no secrets, no geometry, no device activity."""

from __future__ import annotations

import json

import pytest

from opcua_workbench.config import read_json_document
from opcua_workbench.errors import ProjectError
from opcua_workbench.project import (
    PROJECT_FORMAT,
    PROJECT_VERSION,
    ProjectDocument,
    ProjectSession,
)


def test_project_round_trip_has_no_geometry(tmp_path) -> None:
    path = tmp_path / "line.opcua-project.json"
    project = ProjectDocument(
        sessions=[ProjectSession(name="Line 1", endpoint_url="opc.tcp://lab:4840", start_node_id="ns=2;s=Line1")],
        active_session=0,
    )
    project.save(path)

    document = read_json_document(path)
    assert document is not None
    assert document["format"] == PROJECT_FORMAT
    assert document["version"] == PROJECT_VERSION
    assert "dock_state" not in json.dumps(document)
    assert "window_state" not in json.dumps(document)

    loaded = ProjectDocument.load(path)
    assert loaded.sessions[0].start_node_id == "ns=2;s=Line1"
    assert loaded.active_session == 0


def test_a_newer_project_is_refused_with_an_explanation() -> None:
    with pytest.raises(ProjectError, match="newer build"):
        ProjectDocument.from_dict({"format": PROJECT_FORMAT, "version": PROJECT_VERSION + 1, "sessions": []})


def test_a_foreign_document_is_refused() -> None:
    with pytest.raises(ProjectError, match="not an OPC UA Workbench project"):
        ProjectDocument.from_dict({"format": "something-else", "version": 1})


def test_a_project_that_names_a_secret_is_refused(tmp_path) -> None:
    path = tmp_path / "tampered.json"
    path.write_text(
        json.dumps(
            {
                "format": PROJECT_FORMAT,
                "version": PROJECT_VERSION,
                "sessions": [{"name": "x", "endpoint_url": "opc.tcp://x"}],
                "password": "sentinel",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ProjectError, match="password"):
        ProjectDocument.load(path)


def test_unknown_keys_are_filtered() -> None:
    project = ProjectDocument.from_dict(
        {
            "format": PROJECT_FORMAT,
            "version": 1,
            "sessions": [{"name": "x", "endpoint_url": "opc.tcp://x", "unknown": 1}],
            "unknown": True,
        }
    )
    assert project.sessions[0].name == "x"


def test_problems_name_an_empty_project_and_a_bad_index() -> None:
    empty = ProjectDocument()
    assert empty.problems()
    bad_index = ProjectDocument(sessions=[ProjectSession(name="x")], active_session=5)
    assert any("outside" in item for item in bad_index.problems())
