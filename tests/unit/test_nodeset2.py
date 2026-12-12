"""NodeSet2 export and import round-trip facts."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from opcua_workbench.errors import ExportError
from opcua_workbench.exporters import (
    address_space_from_nodeset2,
    load_snapshot_file,
    nodeset2_text,
    write_nodeset2,
)
from opcua_workbench.exporters.nodeset2 import NODESET_NAMESPACE
from opcua_workbench.models import AddressSpace, Edge, NamespaceEntry, NodeRecord


def _space() -> AddressSpace:
    return AddressSpace(
        endpoint_url="opc.tcp://127.0.0.1:4840",
        roots=["ns=2;s=Line1"],
        nodes={
            "ns=2;s=Line1": NodeRecord(
                node_id="ns=2;s=Line1",
                browse_name="2:Line1",
                display_name="Line1",
                node_class="Object",
                namespace_uri="urn:demo",
            ),
            "ns=2;s=Temperature": NodeRecord(
                node_id="ns=2;s=Temperature",
                browse_name="2:Temperature",
                display_name="Temperature",
                node_class="Variable",
                data_type="i=11",
                value_rank="-1",
                description="Line temperature",
                namespace_uri="urn:demo",
            ),
            "ns=2;s=Firmware": NodeRecord(
                node_id="ns=2;s=Firmware",
                browse_name="2:Firmware",
                node_class="NotANodeSet2Class",
            ),
        },
        edges=[Edge(source="ns=2;s=Line1", target="ns=2;s=Temperature", reference_type="i=47")],
        namespaces=[NamespaceEntry(index=0, uri="http://opcfoundation.org/UA/"), NamespaceEntry(index=2, uri="urn:demo")],
    )


def test_the_document_is_a_uanodeset_with_the_namespace_uris() -> None:
    root = ET.fromstring(nodeset2_text(_space()))
    assert root.tag == f"{{{NODESET_NAMESPACE}}}UANodeSet"
    uris = [uri.text for uri in root.iter(f"{{{NODESET_NAMESPACE}}}Uri")]
    assert uris == ["urn:demo"]
    objects = [element for element in root if element.tag.endswith("UAObject")]
    assert [element.get("NodeId") for element in objects] == ["ns=2;s=Line1"]


def test_a_variable_keeps_its_data_type_rank_and_reference() -> None:
    root = ET.fromstring(nodeset2_text(_space()))
    variables = [element for element in root if element.tag.endswith("UAVariable")]
    assert len(variables) == 1
    variable = variables[0]
    assert variable.get("BrowseName") == "2:Temperature"
    assert variable.get("DataType") == "i=11"
    assert variable.get("ValueRank") == "-1"
    references = [ref for ref in variable.iter() if ref.tag.endswith("Reference")]
    assert references == []
    descriptions = [element.text for element in variable if element.tag.endswith("Description")]
    assert descriptions == ["Line temperature"]

    # The forward reference belongs to the node it starts at.
    objects = [element for element in root if element.tag.endswith("UAObject")]
    object_references = [ref for ref in objects[0].iter() if ref.tag.endswith("Reference")]
    assert [(ref.get("ReferenceType"), ref.text) for ref in object_references] == [
        ("i=47", "ns=2;s=Temperature")
    ]


def test_a_class_that_nodeset2_cannot_express_is_named_not_written_wrongly() -> None:
    text = nodeset2_text(_space())
    assert "Firmware" not in text.replace(
        "not expressible as NodeSet2: ns=2;s=Firmware (NotANodeSet2Class)", ""
    )
    assert "not expressible as NodeSet2: ns=2;s=Firmware (NotANodeSet2Class)" in text


def test_the_round_trip_keeps_nodes_classes_and_references() -> None:
    space = address_space_from_nodeset2(nodeset2_text(_space()))
    assert set(space.nodes) == {"ns=2;s=Line1", "ns=2;s=Temperature"}
    assert space.nodes["ns=2;s=Line1"].node_class == "Object"
    variable = space.nodes["ns=2;s=Temperature"]
    assert variable.node_class == "Variable"
    assert variable.browse_name == "Temperature"
    assert variable.display_name == "Temperature"
    assert variable.data_type == "i=11"
    assert variable.value_rank == "-1"
    assert variable.description == "Line temperature"
    assert [
        (edge.source, edge.target, edge.reference_type) for edge in space.edges
    ] == [("ns=2;s=Line1", "ns=2;s=Temperature", "i=47")]
    # A NodeSet2 document names no download root, and the snapshot says so.
    assert space.roots == ["ns=2;s=Line1"]
    assert any("does not state a download root" in problem for problem in space.errors)


def test_a_doctype_is_refused() -> None:
    with pytest.raises(ExportError, match="DOCTYPE"):
        address_space_from_nodeset2(
            '<?xml version="1.0"?><!DOCTYPE UANodeSet [<!ENTITY x "y">]><UANodeSet/>'
        )


def test_a_document_that_is_not_a_nodeset_is_refused() -> None:
    with pytest.raises(ExportError, match="not a UANodeSet"):
        address_space_from_nodeset2("<html/>")


def test_an_empty_nodeset_is_refused() -> None:
    with pytest.raises(ExportError, match="no node"):
        address_space_from_nodeset2(f'<UANodeSet xmlns="{NODESET_NAMESPACE}"/>')


def test_the_writer_is_atomic_and_the_dispatcher_loads_it_back(tmp_path) -> None:
    target = tmp_path / "snapshot.xml"
    assert write_nodeset2(target, _space()) == str(target)
    assert not (tmp_path / "snapshot.xml.tmp").exists()
    loaded = load_snapshot_file(target)
    assert set(loaded.nodes) == {"ns=2;s=Line1", "ns=2;s=Temperature"}

    with pytest.raises(ExportError, match="neither a JSON snapshot nor a NodeSet2"):
        load_snapshot_file(tmp_path / "snapshot.csv")
