"""Bounded download configuration and snapshot honesty."""

from __future__ import annotations

import pytest

from opcua_workbench import defaults
from opcua_workbench.errors import ConfigurationError
from opcua_workbench.models import AddressSpace, NodeRecord, TraversalConfig


def test_config_is_clamped_to_the_declared_bounds() -> None:
    config = TraversalConfig(
        start_node_ids=["  i=85  ", ""],
        max_nodes=0,
        max_depth=999,
        max_references_per_node=0,
        batch_size=10_000,
        concurrency=0,
    ).normalised()
    assert config.start_node_ids == ["i=85"]
    assert config.max_nodes == 1
    assert config.max_depth == defaults.MAX_DOWNLOAD_MAX_DEPTH
    assert config.max_references_per_node == 1
    assert config.batch_size == defaults.MAX_DOWNLOAD_BATCH_SIZE
    assert config.concurrency == 1


def test_config_needs_a_start_node() -> None:
    with pytest.raises(ConfigurationError, match="start node"):
        TraversalConfig(start_node_ids=["  "]).normalised()


def test_describe_names_the_budget_and_the_optional_reads() -> None:
    unlimited = TraversalConfig(start_node_ids=["i=85"]).normalised().describe()
    assert "no depth limit" in unlimited
    assert "values not read" in unlimited
    assert "descriptions not read" in unlimited

    bounded = TraversalConfig(
        start_node_ids=["i=85"], max_depth=2, include_values=True, include_description=True
    ).normalised()
    text = bounded.describe()
    assert "depth 2" in text
    assert "values included" in text
    assert "descriptions included" in text


def test_summary_text_marks_a_partial_snapshot() -> None:
    space = AddressSpace(endpoint_url="opc.tcp://demo:4840", limits_hit=True)
    space.nodes["i=85"] = NodeRecord(node_id="i=85")
    space.inaccessible["ns=2;s=X"] = "BadTimeout"
    space.references_not_included = 3
    text = space.summary_text()
    assert "partial" in text
    assert "node limit" in text
    assert "1 node(s) could not be read" in text
    assert "3 reference(s) point outside" in text
    assert not space.complete


def test_namespace_uri_is_resolved_from_the_index() -> None:
    from opcua_workbench.models import NamespaceEntry

    space = AddressSpace(namespaces=[NamespaceEntry(0, "http://opcfoundation.org/UA/"), NamespaceEntry(2, "urn:demo")])
    assert space.namespace_uri_of("i=85") == "http://opcfoundation.org/UA/"
    assert space.namespace_uri_of("ns=2;s=Line1") == "urn:demo"
    assert space.namespace_uri_of("ns=9;s=Missing") == ""


def test_an_untouched_snapshot_is_complete() -> None:
    assert AddressSpace().complete
