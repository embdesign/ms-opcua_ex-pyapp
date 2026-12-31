"""``opcua-wb-read`` output: every attribute with its own status (no network)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from opcua_workbench import cli_read
from opcua_workbench.models import NodeAttribute, NodeDetails


def _details() -> NodeDetails:
    details = NodeDetails(
        node_id="ns=2;s=Temperature",
        browse_name="2:Temperature",
        display_name="Temperature",
        node_class="Variable",
        data_type="i=11",
        value_rank="-1 (scalar)",
        value_text="21.5",
        status="Good",
        source_timestamp=datetime(2026, 12, 31, 10, 0, tzinfo=UTC),
    )
    details.attributes.append(NodeAttribute("AccessLevel", "1 (CurrentRead)"))
    return details


def test_the_text_lists_the_node_and_every_attribute_with_its_status() -> None:
    lines = cli_read.detail_lines(_details())
    assert lines[0] == "ns=2;s=Temperature (Variable)"
    assert "  BrowseName: 2:Temperature" in lines
    assert "  DataType: i=11" in lines
    assert "  AccessLevel: 1 (CurrentRead)" in lines
    assert "  Value: 21.5 [Good]" in lines
    assert "  SourceTimestamp: 2026-12-31T10:00:00+00:00" in lines


def test_an_attribute_the_server_refused_says_it_was_not_read() -> None:
    details = NodeDetails(node_id="ns=2;s=Nope", status="BadNodeIdUnknown")
    details.attributes.append(NodeAttribute("Value", "", "BadNodeIdUnknown"))
    details.notes.append("NodeClass could not be read (BadNodeIdUnknown).")
    lines = cli_read.detail_lines(details)
    assert "  Value: not read [BadNodeIdUnknown]" in lines
    assert any(line.startswith("  note: NodeClass could not be read") for line in lines)
    assert not any(line.startswith("  Value: 21") for line in lines)


def test_the_json_document_keeps_the_status_of_every_attribute() -> None:
    document = cli_read.node_read_document(_details())
    assert document["node_id"] == "ns=2;s=Temperature"
    assert document["status"] == "Good"
    assert document["value"] == "21.5"
    assert document["source_timestamp"] == "2026-12-31T10:00:00+00:00"
    attributes = {item["name"]: item for item in document["attributes"]}
    assert attributes["DataType"]["value"] == "i=11"
    assert attributes["AccessLevel"]["status"] == "Good"


def test_the_parser_requires_at_least_one_node_and_defaults_to_text() -> None:
    parser = cli_read.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--endpoint", "opc.tcp://127.0.0.1:4840"])
    args = parser.parse_args(
        ["--endpoint", "opc.tcp://127.0.0.1:4840", "--node", "i=85", "--node", "ns=2;s=Line1"]
    )
    assert args.node == ["i=85", "ns=2;s=Line1"]
    assert args.json is False
