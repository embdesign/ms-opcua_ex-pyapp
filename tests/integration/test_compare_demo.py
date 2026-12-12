"""Comparison of two downloads from the demo server."""

from __future__ import annotations

from opcua_workbench.compare import compare_address_spaces
from opcua_workbench.config import ConnectionSettings
from opcua_workbench.models import ComparisonConfig, TraversalConfig

LINE1 = "ns=2;s=Line1"


async def _download(service, *, root: str = LINE1, values: bool = True, max_depth: int = 0):
    return await service.download(
        TraversalConfig(start_node_ids=[root], max_nodes=500, max_depth=max_depth, include_values=values)
    )


async def test_two_downloads_of_the_same_subtree_are_equal(service, demo_model) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    reference = await _download(service)
    candidate = await _download(service)
    result = compare_address_spaces(reference, candidate)
    assert result.reference_nodes > 2
    assert not result.has_differences(), [d.__dict__ for d in result.differences]
    assert result.like_for_like
    assert result.reference_endpoint == result.candidate_endpoint


async def test_a_depth_cut_shows_up_as_missing_nodes_and_a_warning(service, demo_model) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    deep = await _download(service, root="i=85", values=False, max_depth=0)
    shallow = await _download(service, root="i=85", values=False, max_depth=1)
    result = compare_address_spaces(deep, shallow)
    assert result.missing > 0
    assert any(
        "not followed" in item or "point outside their snapshot" in item for item in result.warnings
    ), result.warnings


async def test_unread_values_are_warned_about_not_compared(service, demo_model) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    with_values = await _download(service, values=True)
    without_values = await _download(service, values=False)
    result = compare_address_spaces(
        with_values, without_values, ComparisonConfig(compare_values=True, compare_references=False)
    )
    assert not any(d.attribute == "value" for d in result.differences)
    assert any("Values were not read in the candidate" in item for item in result.warnings)
    assert not result.like_for_like
