"""Versioned JSON/CSV address-space export."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from opcua_workbench.errors import ExportError
from opcua_workbench.exporters import (
    ADDRESS_SPACE_FORMAT,
    CSV_COLUMNS,
    FORMAT_VERSION,
    csv_text,
    document,
    write_address_space,
)
from opcua_workbench.models import (
    AddressSpace,
    Edge,
    NamespaceEntry,
    NodeAttribute,
    NodeRecord,
    TraversalConfig,
)


def _space(*, include_values: bool = True) -> AddressSpace:
    space = AddressSpace(
        endpoint_url="opc.tcp://demo:4840",
        roots=["i=85"],
        namespaces=[NamespaceEntry(0, "http://opcfoundation.org/UA/")],
        config=TraversalConfig(
            start_node_ids=["i=85"], include_values=include_values, include_description=True
        ).normalised(),
    )
    space.nodes["i=85"] = NodeRecord(
        node_id="i=85",
        browse_name="Objects",
        display_name="Objects",
        node_class="Object",
        namespace_uri="http://opcfoundation.org/UA/",
        depth=0,
    )
    space.nodes["ns=2;s=Temperature"] = NodeRecord(
        node_id="ns=2;s=Temperature",
        browse_name="Temperature",
        display_name="Temperature",
        node_class="Variable",
        data_type="i=11",
        value_rank="-1 (scalar)",
        value_text="21.5",
        description="Line temperature, comma, and a\nnewline",
        namespace_uri="urn:demo",
        depth=1,
        attributes=[NodeAttribute("AccessLevel", "3")],
        unavailable={"Value": "BadNotReadable"},
        errors=["sample note"],
    )
    space.edges.append(Edge("i=85", "ns=2;s=Temperature", "i=47"))
    return space


def test_document_is_versioned_and_records_the_budget() -> None:
    payload = document(_space())
    assert payload["format"] == ADDRESS_SPACE_FORMAT
    assert payload["format_version"] == FORMAT_VERSION
    assert payload["source"]["start_node_ids"] == ["i=85"]
    assert payload["source"]["traversal"]["include_values"] is True
    assert payload["summary"]["nodes"] == 2
    assert payload["summary"]["references"] == 1
    assert payload["summary"]["complete"] is True
    assert payload["summary"]["descriptions_included"] is True


def test_values_and_descriptions_are_omitted_when_not_read() -> None:
    payload = document(_space(include_values=False))
    node = next(item for item in payload["nodes"] if item["node_id"] == "ns=2;s=Temperature")
    assert "value" not in node
    assert payload["summary"]["values_included"] is False


def test_node_payload_keeps_unavailable_attributes_and_notes() -> None:
    payload = document(_space())
    node = next(item for item in payload["nodes"] if item["node_id"] == "ns=2;s=Temperature")
    assert node["unavailable"] == {"Value": "BadNotReadable"}
    assert node["errors"] == ["sample note"]
    assert node["depth"] == 1


def test_csv_has_the_declared_columns_and_escapes_text() -> None:
    text = csv_text(_space())
    rows = list(csv.DictReader(io.StringIO(text)))
    assert tuple(rows[0]) == CSV_COLUMNS
    temperature = next(row for row in rows if row["node_id"] == "ns=2;s=Temperature")
    assert temperature["value"] == "21.5"
    assert temperature["description"] == "Line temperature, comma, and a\nnewline"
    assert temperature["unavailable_attributes"] == "Value=BadNotReadable"


def test_write_json_and_csv(tmp_path) -> None:
    space = _space()
    json_path = write_address_space(tmp_path / "space.json", space)
    csv_path = write_address_space(tmp_path / "space.csv", space)
    assert json.loads(Path(json_path).read_text(encoding="utf-8"))["format"] == ADDRESS_SPACE_FORMAT
    assert "node_id" in Path(csv_path).read_text(encoding="utf-8-sig").splitlines()[0]
    assert not list(tmp_path.glob("*.tmp"))


def test_an_unsupported_suffix_is_refused(tmp_path) -> None:
    with pytest.raises(ExportError, match="json or .csv"):
        write_address_space(tmp_path / "space.xml", _space())
