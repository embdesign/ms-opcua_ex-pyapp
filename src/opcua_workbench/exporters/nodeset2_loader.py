"""NodeSet2 (UANodeSet XML) reading.

The loader restores the facts the document holds: nodes with their class, browse
name, display name and description, variable data types/value ranks, and the
references between nodes the document contains. It never invents an endpoint, a
timestamp, a value or a download root, and it refuses a DOCTYPE (an XML document
that declares entities is not data this tool accepts).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from ..errors import ExportError
from ..models import AddressSpace, Edge, NamespaceEntry, NodeRecord, TraversalConfig
from .nodeset2 import CLASS_ELEMENTS

_ELEMENT_CLASSES = {element: node_class for node_class, element in CLASS_ELEMENTS.items()}
_NS_PREFIX = "{http://opcfoundation.org/UA/2011/03/UANodeSet.xsd}"
_DOCTYPE_RE = re.compile(r"<!DOCTYPE", re.IGNORECASE)


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _text(element: ET.Element | None) -> str:
    return "" if element is None or element.text is None else element.text.strip()


def _split_browse_name(value: str) -> tuple[int, str]:
    if ":" in value:
        prefix, rest = value.split(":", 1)
        if prefix.isdigit():
            return int(prefix), rest
    return 0, value


def address_space_from_nodeset2(text: str) -> AddressSpace:
    """Build a snapshot from UANodeSet XML text."""
    if _DOCTYPE_RE.search(text):
        raise ExportError("A NodeSet2 document with a DOCTYPE declaration is refused.")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ExportError(f"The NodeSet2 document is not well-formed XML: {exc}.") from exc
    if _local(root.tag) != "UANodeSet":
        raise ExportError("The document is not a UANodeSet (no UANodeSet root element).")

    uris: list[str] = [""]
    for element in root.iter():
        if _local(element.tag) == "NamespaceUris":
            uris.extend(_text(child) for child in element if _local(child.tag) == "Uri")
            break
    namespaces = [NamespaceEntry(index=index, uri=uri) for index, uri in enumerate(uris)]

    aliases: dict[str, str] = {}
    for element in root.iter():
        if _local(element.tag) == "Aliases":
            for alias in element:
                if _local(alias.tag) == "Alias":
                    name = alias.get("Alias") or ""
                    if name:
                        aliases[name] = _text(alias)
            break

    space = AddressSpace(endpoint_url="", namespaces=namespaces)
    order: list[str] = []
    for element in root:
        node_class = _ELEMENT_CLASSES.get(_local(element.tag))
        node_id = element.get("NodeId") or ""
        if node_class is None or not node_id:
            continue
        index, name = _split_browse_name(element.get("BrowseName") or "")
        uri = namespaces[index].uri if index < len(namespaces) else ""
        record = NodeRecord(
            node_id=node_id,
            browse_name=name,
            display_name="",
            node_class=node_class,
            namespace_uri=uri,
        )
        for child in element:
            child_name = _local(child.tag)
            if child_name == "DisplayName":
                record.display_name = _text(child)
            elif child_name == "Description":
                record.description = _text(child)
            elif child_name == "References":
                for reference in child:
                    if _local(reference.tag) != "Reference":
                        continue
                    reference_type = reference.get("ReferenceType") or ""
                    target = _text(reference)
                    space.edges.append(
                        Edge(
                            source=node_id,
                            target=aliases.get(target, target),
                            reference_type=aliases.get(reference_type, reference_type),
                        )
                    )
        if node_class in {"Variable", "VariableType"}:
            record.data_type = aliases.get(element.get("DataType") or "", element.get("DataType") or "")
            record.value_rank = element.get("ValueRank") or ""
        space.nodes[node_id] = record
        order.append(node_id)

    targets = {edge.target for edge in space.edges}
    roots = [node_id for node_id in order if node_id not in targets]
    if roots:
        space.roots = roots[:1]
    elif order:
        space.roots = order[:1]
    space.errors.append(
        "A NodeSet2 document does not state a download root; the scope is reported from the "
        f"first node ({space.roots[0] if space.roots else 'none'})."
    )
    if not space.nodes:
        raise ExportError("The NodeSet2 document contains no node this tool can read.")
    space.config = TraversalConfig(start_node_ids=space.roots or [order[0]]).normalised()
    return space


def load_nodeset2(path: Path | str) -> AddressSpace:
    """Read a ``.xml`` NodeSet2 file into a snapshot."""
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ExportError(f"{target} could not be read: {exc}.") from exc
    return address_space_from_nodeset2(text)


__all__ = ["address_space_from_nodeset2", "load_nodeset2"]
