"""Offline comparison: identity, buckets and like-for-like honesty."""

from __future__ import annotations

from opcua_workbench.compare import compare_address_spaces, qualified_key
from opcua_workbench.models import (
    AddressSpace,
    ComparisonConfig,
    Edge,
    NamespaceEntry,
    NodeRecord,
    TraversalConfig,
)

URI = "urn:demo"
NS0 = "http://opcfoundation.org/UA/"


def _space(
    *,
    endpoint: str = "opc.tcp://demo:4840",
    values: bool = True,
    descriptions: bool = False,
    roots: tuple[str, ...] = ("i=85",),
) -> AddressSpace:
    return AddressSpace(
        endpoint_url=endpoint,
        roots=list(roots),
        namespaces=[NamespaceEntry(0, NS0), NamespaceEntry(2, URI)],
        config=TraversalConfig(
            start_node_ids=list(roots),
            include_values=values,
            include_description=descriptions,
        ).normalised(),
    )


def _node(space: AddressSpace, node_id: str, **fields) -> NodeRecord:
    record = NodeRecord(node_id=node_id, namespace_uri=space.namespace_uri_of(node_id), **fields)
    space.nodes[node_id] = record
    return record


def _pair() -> tuple[AddressSpace, AddressSpace]:
    reference = _space()
    candidate = _space()
    for space in (reference, candidate):
        _node(space, "i=85", browse_name="Objects", display_name="Objects", node_class="Object")
        _node(
            space,
            "ns=2;s=Temperature",
            browse_name="Temperature",
            display_name="Temperature",
            node_class="Variable",
            data_type="i=11",
            value_rank="-1 (scalar)",
            value_text="21.5",
        )
        space.edges.append(Edge("i=85", "ns=2;s=Temperature", "i=47"))
    return reference, candidate


def test_identical_snapshots_have_no_differences() -> None:
    reference, candidate = _pair()
    result = compare_address_spaces(reference, candidate)
    assert not result.has_differences()
    assert result.like_for_like
    assert "0 changed" in result.summary_text()
    assert "like-for-like" in result.summary_text()


def test_identity_uses_the_namespace_uri_not_the_index() -> None:
    reference, candidate = _pair()
    # The candidate session uses namespace index 5 for the same URI.
    candidate.nodes = {}
    candidate.namespaces = [NamespaceEntry(0, NS0), NamespaceEntry(5, URI)]
    _node(candidate, "i=85", display_name="Objects", node_class="Object")
    _node(
        candidate,
        "ns=5;s=Temperature",
        display_name="Temperature",
        node_class="Variable",
        data_type="i=11",
        value_rank="-1 (scalar)",
        value_text="21.5",
    )
    candidate.edges.append(Edge("i=85", "ns=5;s=Temperature", "i=47"))

    result = compare_address_spaces(reference, candidate)
    assert not result.has_differences(), [d.__dict__ for d in result.differences]
    assert qualified_key("ns=5;s=Temperature", URI) == qualified_key("ns=2;s=Temperature", URI)


def test_missing_extra_and_changed_rows() -> None:
    reference, candidate = _pair()
    _node(reference, "ns=2;s=Pressure", display_name="Pressure", node_class="Variable", value_text="1.2")
    _node(candidate, "ns=2;s=Speed", display_name="Speed", node_class="Variable", value_text="1500")
    candidate.nodes["ns=2;s=Temperature"].value_text = "22.0"

    result = compare_address_spaces(reference, candidate)
    assert result.missing == 1
    assert result.extra == 1
    assert result.changed == 1
    changed = next(d for d in result.differences if d.kind == "changed")
    assert changed.attribute == "value"
    assert changed.reference_value == "21.5"
    assert changed.candidate_value == "22.0"


def test_values_are_not_compared_when_a_side_did_not_read_them() -> None:
    reference, _candidate = _pair()
    candidate = _space(values=False)
    _node(candidate, "i=85", display_name="Objects", node_class="Object")
    _node(
        candidate,
        "ns=2;s=Temperature",
        display_name="Temperature",
        node_class="Variable",
        data_type="i=11",
        value_rank="-1 (scalar)",
        value_text="",
    )
    candidate.edges.append(Edge("i=85", "ns=2;s=Temperature", "i=47"))

    result = compare_address_spaces(reference, candidate)
    assert not any(d.attribute == "value" for d in result.differences)
    assert any("Values were not read in the candidate" in item for item in result.warnings)
    assert not result.like_for_like


def test_a_partial_snapshot_is_warned_about_and_not_like_for_like() -> None:
    reference, candidate = _pair()
    candidate.limits_hit = True
    result = compare_address_spaces(reference, candidate)
    assert any("partial" in item for item in result.warnings)
    assert not result.like_for_like


def test_different_start_nodes_are_not_like_for_like() -> None:
    reference, candidate = _pair()
    candidate.roots = ["ns=2;s=Line1"]
    result = compare_address_spaces(reference, candidate)
    assert any("different start nodes" in item for item in result.warnings)
    assert not result.like_for_like


def test_reference_differences_are_reported_per_edge() -> None:
    reference, candidate = _pair()
    candidate.edges.clear()
    result = compare_address_spaces(reference, candidate)
    assert result.changed == 1
    reference_row = next(d for d in result.differences if d.attribute == "references")
    assert "only in the reference" in reference_row.detail


def test_edges_outside_a_snapshot_are_counted_not_compared() -> None:
    reference, candidate = _pair()
    reference.edges.append(Edge("ns=2;s=Temperature", "ns=2;s=Outside", "i=46"))
    result = compare_address_spaces(reference, candidate)
    assert any("point outside their snapshot" in item for item in result.warnings)


def test_counts_stay_complete_when_the_listing_is_capped() -> None:
    reference, candidate = _pair()
    for index in range(5):
        _node(candidate, f"ns=2;s=Extra{index}", display_name=f"Extra{index}", node_class="Variable")
    result = compare_address_spaces(reference, candidate, ComparisonConfig(max_differences=2))
    assert result.extra == 5
    assert len(result.differences) == 2
    assert result.truncated == 3
    assert "3 more row(s) not listed" in result.summary_text()


def test_descriptions_are_only_compared_when_requested() -> None:
    reference = _space(descriptions=True)
    candidate = _space(descriptions=True)
    _node(reference, "i=85", display_name="Objects", node_class="Object", description="a")
    _node(candidate, "i=85", display_name="Objects", node_class="Object", description="b")

    off = compare_address_spaces(reference, candidate, ComparisonConfig(compare_descriptions=False))
    assert not off.has_differences()

    on = compare_address_spaces(reference, candidate, ComparisonConfig(compare_descriptions=True))
    assert on.changed == 1
    assert on.differences[0].attribute == "description"
