"""Loading a versioned address-space document back into a snapshot."""

from __future__ import annotations

import json

import pytest

from opcua_workbench.errors import ExportError
from opcua_workbench.exporters import (
    ADDRESS_SPACE_FORMAT,
    FORMAT_VERSION,
    address_space_from_document,
    document,
    load_address_space,
    write_address_space,
)
from opcua_workbench.models import (
    AddressSpace,
    Edge,
    NamespaceEntry,
    NodeRecord,
    TraversalConfig,
)


def _space(*, values: bool = True, descriptions: bool = True) -> AddressSpace:
    space = AddressSpace(
        endpoint_url="opc.tcp://demo:4840",
        roots=["i=85"],
        namespaces=[NamespaceEntry(0, "http://opcfoundation.org/UA/"), NamespaceEntry(2, "urn:demo")],
        config=TraversalConfig(
            start_node_ids=["i=85"],
            max_nodes=500,
            include_values=values,
            include_description=descriptions,
        ).normalised(),
    )
    space.nodes["i=85"] = NodeRecord(
        node_id="i=85",
        browse_name="Objects",
        display_name="Objects",
        node_class="Object",
        namespace_uri="http://opcfoundation.org/UA/",
    )
    space.nodes["ns=2;s=Temperature"] = NodeRecord(
        node_id="ns=2;s=Temperature",
        browse_name="Temperature",
        display_name="Temperature",
        node_class="Variable",
        data_type="i=11",
        value_rank="-1 (scalar)",
        value_text="21.5",
        description="line temperature",
        namespace_uri="urn:demo",
        depth=1,
        unavailable={"Value": "BadNotReadable"},
        errors=["a note"],
    )
    space.edges.append(Edge("i=85", "ns=2;s=Temperature", "i=47", "HasComponent"))
    space.inaccessible["ns=2;s=Broken"] = "BadTimeout"
    space.limits_hit = True
    return space


def test_export_then_load_restores_the_snapshot(tmp_path) -> None:
    space = _space()
    path = write_address_space(tmp_path / "space.json", space)
    loaded = load_address_space(path)

    assert loaded.endpoint_url == space.endpoint_url
    assert loaded.roots == ["i=85"]
    assert loaded.node_count == 2
    assert loaded.edge_count == 1
    assert loaded.limits_hit is True
    assert loaded.inaccessible == {"ns=2;s=Broken": "BadTimeout"}
    assert loaded.config.include_values is True
    assert loaded.config.include_description is True
    assert loaded.config.max_nodes == 500

    temperature = loaded.nodes["ns=2;s=Temperature"]
    assert temperature.value_text == "21.5"
    assert temperature.description == "line temperature"
    assert temperature.unavailable == {"Value": "BadNotReadable"}
    assert temperature.errors == ["a note"]
    assert temperature.namespace_uri == "urn:demo"


def test_omitted_values_and_descriptions_stay_empty() -> None:
    payload = document(_space(values=False, descriptions=False))
    loaded = address_space_from_document(payload)
    temperature = loaded.nodes["ns=2;s=Temperature"]
    assert temperature.value_text == ""
    assert temperature.description == ""
    assert loaded.config.include_values is False


def test_unknown_keys_are_ignored() -> None:
    payload = document(_space())
    payload["future_block"] = {"anything": 1}
    payload["nodes"][0]["future_field"] = "ignored"
    assert address_space_from_document(payload).node_count == 2


def test_a_newer_format_is_refused() -> None:
    payload = document(_space())
    payload["format_version"] = FORMAT_VERSION + 1
    with pytest.raises(ExportError, match="newer build"):
        address_space_from_document(payload)


def test_a_foreign_document_is_refused() -> None:
    with pytest.raises(ExportError, match="not an OPC UA Workbench"):
        address_space_from_document({"format": "something-else", "format_version": 1})


def test_a_node_without_an_id_is_refused() -> None:
    payload = document(_space())
    payload["nodes"].append({"display_name": "nameless"})
    with pytest.raises(ExportError, match="no node_id"):
        address_space_from_document(payload)


def test_a_document_without_start_nodes_is_refused() -> None:
    payload = document(_space())
    payload["source"]["start_node_ids"] = []
    with pytest.raises(ExportError, match="no start node"):
        address_space_from_document(payload)


def test_only_json_documents_are_loaded(tmp_path) -> None:
    target = tmp_path / "space.csv"
    target.write_text("node_id\n", encoding="utf-8")
    with pytest.raises(ExportError, match=".json"):
        load_address_space(target)


def test_invalid_json_is_reported_with_the_path(tmp_path) -> None:
    target = tmp_path / "space.json"
    target.write_text("{not json", encoding="utf-8")
    with pytest.raises(ExportError, match="not valid JSON"):
        load_address_space(target)


def test_the_document_is_plain_json() -> None:
    payload = json.loads(json.dumps(document(_space())))
    assert payload["format"] == ADDRESS_SPACE_FORMAT
    assert payload["summary"]["complete"] is False
