"""Qt- and asyncua-free document writers."""

from __future__ import annotations

from pathlib import Path

from ..errors import ExportError
from ..models import AddressSpace
from .address_space import (
    ADDRESS_SPACE_FORMAT,
    CSV_COLUMNS,
    FORMAT_VERSION,
    csv_text,
    document,
    json_text,
    write_address_space,
)
from .address_space_loader import address_space_from_document, load_address_space
from .comparison import COMPARISON_FORMAT, comparison_document, write_comparison
from .nodeset2 import nodeset2_text, write_nodeset2
from .nodeset2_loader import address_space_from_nodeset2, load_nodeset2
from .status import STATUS_FORMAT, status_document, write_server_status


def load_snapshot_file(path: Path | str) -> AddressSpace:
    """Load one saved snapshot by suffix: ``.json`` or ``.xml`` (NodeSet2)."""
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix == ".json":
        return load_address_space(target)
    if suffix == ".xml":
        return load_nodeset2(target)
    raise ExportError(f"{target.name} is neither a JSON snapshot nor a NodeSet2 document.")

__all__ = [
    "ADDRESS_SPACE_FORMAT",
    "COMPARISON_FORMAT",
    "CSV_COLUMNS",
    "FORMAT_VERSION",
    "STATUS_FORMAT",
    "address_space_from_document",
    "address_space_from_nodeset2",
    "comparison_document",
    "csv_text",
    "document",
    "json_text",
    "load_address_space",
    "load_nodeset2",
    "load_snapshot_file",
    "nodeset2_text",
    "status_document",
    "write_address_space",
    "write_comparison",
    "write_nodeset2",
    "write_server_status",
]
