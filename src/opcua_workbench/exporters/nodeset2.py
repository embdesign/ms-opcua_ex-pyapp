"""NodeSet2 (UANodeSet XML) export of a snapshot.

The writer serialises the snapshot it is given: the nodes, their display names and
descriptions when they were read, their data type/value rank for variables, and the
references between nodes the snapshot actually contains. Nothing here reads a
server, and a node whose class cannot be expressed in NodeSet2 is skipped with an
explicit comment instead of being written as a wrong class.

The import half lives in :mod:`opcua_workbench.exporters.nodeset2_loader`; both use
only ``xml.etree``, so an export can be re-read without a session.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..models import AddressSpace, NodeRecord

NODESET_NAMESPACE = "http://opcfoundation.org/UA/2011/03/UANodeSet.xsd"

#: NodeSet2 element per node class (the part after the ``UA`` prefix).
CLASS_ELEMENTS = {
    "Object": "UAObject",
    "Variable": "UAVariable",
    "Method": "UAMethod",
    "ObjectType": "UAObjectType",
    "VariableType": "UAVariableType",
    "DataType": "UADataType",
    "ReferenceType": "UAReferenceType",
    "View": "UAView",
}


def _browse_name(record: NodeRecord, namespaces: list[Any], index_by_uri: dict[str, int]) -> str:
    """NodeSet2 BrowseName text: ``index:Name`` (namespace URIs are written once)."""
    name = record.browse_name
    if ":" in name:
        prefix, rest = name.split(":", 1)
        if prefix.isdigit():
            index = int(prefix)
            uri = next((item.uri for item in namespaces if item.index == index), "")
            if uri:
                return f"{index_by_uri.get(uri, index)}:{rest}"
            return f"{index}:{rest}"
    return f"0:{name}" if name else ""


def _attribute(record: NodeRecord, name: str) -> str:
    for attribute in record.attributes:
        if attribute.name == name:
            return attribute.value
    return ""


def nodeset2_text(space: AddressSpace) -> str:
    """The UANodeSet XML text for one snapshot."""
    index_by_uri = {entry.uri: entry.index for entry in space.namespaces if entry.uri}

    root = ET.Element("UANodeSet", {"xmlns": NODESET_NAMESPACE})
    root.set("LastModified", (space.finished or datetime.now(UTC)).astimezone(UTC).isoformat())

    uris = [entry.uri for entry in space.namespaces if entry.index > 0 and entry.uri]
    if uris:
        namespace_uris = ET.SubElement(root, "NamespaceUris")
        for uri in uris:
            ET.SubElement(namespace_uris, "Uri").text = uri

    # A comment keeps the observation's honesty next to the data it describes.
    root.append(
        ET.Comment(
            " Bounded observation: "
            f"{space.node_count} node(s), {space.edge_count} reference(s), "
            f"complete={'yes' if space.complete else 'no'}, "
            f"values={'included' if space.config.include_values else 'not read'}, "
            f"descriptions={'included' if space.config.include_description else 'not read'} "
        )
    )

    skipped: list[str] = []
    for node_id, record in space.nodes.items():
        element_name = CLASS_ELEMENTS.get(record.node_class)
        if element_name is None:
            skipped.append(f"{node_id} ({record.node_class or 'unknown class'})")
            continue
        element = ET.SubElement(root, element_name)
        element.set("NodeId", node_id)
        browse_name = _browse_name(record, space.namespaces, index_by_uri)
        if browse_name:
            element.set("BrowseName", browse_name)
        if record.node_class in {"Variable", "VariableType"}:
            data_type = _attribute(record, "DataType") or record.data_type
            if data_type:
                element.set("DataType", data_type)
            value_rank = _attribute(record, "ValueRank") or record.value_rank
            if value_rank:
                element.set("ValueRank", value_rank)
        if record.display_name:
            ET.SubElement(element, "DisplayName").text = record.display_name
        if record.description:
            ET.SubElement(element, "Description").text = record.description
        references = [edge for edge in space.edges if edge.source == node_id]
        if references:
            references_element = ET.SubElement(element, "References")
            for edge in references:
                if edge.target not in space.nodes:
                    continue
                reference = ET.SubElement(references_element, "Reference")
                reference.set("ReferenceType", edge.reference_type)
                reference.text = edge.target

    for entry in skipped:
        root.append(ET.Comment(f" not expressible as NodeSet2: {entry} "))

    ET.indent(root, space="  ")
    text = ET.tostring(root, encoding="unicode", xml_declaration=False)
    return '<?xml version="1.0" encoding="utf-8"?>\n' + text + "\n"


def write_nodeset2(path: Path | str, space: AddressSpace) -> str:
    """Write the NodeSet2 file atomically; returns the path text."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(nodeset2_text(space), encoding="utf-8")
    temporary.replace(target)
    return str(target)


__all__ = ["CLASS_ELEMENTS", "NODESET_NAMESPACE", "nodeset2_text", "write_nodeset2"]
