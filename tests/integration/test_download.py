"""Bounded download against the demo server, including the cuts."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from opcua_workbench.config import ConnectionSettings
from opcua_workbench.exporters import write_address_space
from opcua_workbench.models import TraversalConfig


async def _connected(service, model):
    await service.connect(ConnectionSettings(endpoint_url=model.endpoint))
    return service


async def test_download_reads_structure_values_and_descriptions(service, demo_model) -> None:
    await _connected(service, demo_model)
    config = TraversalConfig(
        start_node_ids=["i=85"],
        max_nodes=20_000,
        include_values=True,
        include_description=True,
    )
    progress = []
    space = await service.download(config, progress=progress.append)

    assert space.node_count > 3
    assert space.edge_count >= space.node_count - 1
    assert space.complete, space.summary_text()
    assert space.finished is not None
    assert space.config.include_values
    assert progress and progress[-1].phase == "done"

    by_name = {record.display_name: record for record in space.nodes.values()}
    assert {"Line1", "Temperature", "Samples", "DeviceConfig"} <= set(by_name)
    temperature = by_name["Temperature"]
    assert temperature.node_class == "Variable"
    assert temperature.value_text == "21.5"
    assert temperature.value_rank.startswith("-1 (scalar")
    assert temperature.namespace_uri == "urn:opcua-workbench:demo"
    assert by_name["Samples"].value_rank.startswith("0 (one or more dimensions")

    line1 = by_name["Line1"]
    sources = {edge.source for edge in space.edges}
    assert line1.node_id in sources


async def test_the_node_budget_is_a_cut_not_an_inventory(service, demo_model) -> None:
    await _connected(service, demo_model)
    space = await service.download(TraversalConfig(start_node_ids=["i=85"], max_nodes=2))
    assert space.node_count <= 2
    assert space.limits_hit
    assert not space.complete
    assert "partial" in space.summary_text()
    assert space.references_not_included >= 1


async def test_depth_zero_is_unlimited_and_depth_one_stops_at_the_children(
    service, demo_model
) -> None:
    await _connected(service, demo_model)
    shallow = await service.download(TraversalConfig(start_node_ids=["i=85"], max_depth=1, max_nodes=20_000))
    names = {record.display_name for record in shallow.nodes.values()}
    assert "Line1" in names
    assert "Temperature" not in names

    unlimited = await service.download(TraversalConfig(start_node_ids=["i=85"], max_nodes=20_000))
    assert "Temperature" in {record.display_name for record in unlimited.nodes.values()}


async def test_should_stop_reports_a_cancelled_partial_snapshot(service, demo_model) -> None:
    await _connected(service, demo_model)
    space = await service.download(
        TraversalConfig(start_node_ids=["i=85"], max_nodes=20_000), should_stop=lambda: True
    )
    assert space.cancelled
    assert not space.complete
    assert space.node_count == 1  # only the root was known before the stop


async def test_download_can_be_exported_and_re_read(tmp_path, service, demo_model) -> None:
    await _connected(service, demo_model)
    space = await service.download(
        TraversalConfig(start_node_ids=["i=85"], max_nodes=20_000, include_values=True)
    )
    json_path = write_address_space(tmp_path / "space.json", space)
    csv_path = write_address_space(tmp_path / "space.csv", space)

    payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
    assert payload["format"] == "opcua-workbench-address-space"
    assert payload["summary"]["complete"] is True
    assert payload["summary"]["values_included"] is True
    assert any(node["node_id"].startswith("ns=2;") for node in payload["nodes"])

    rows = list(csv.DictReader(io.StringIO(Path(csv_path).read_text(encoding="utf-8-sig"))))
    assert len(rows) == payload["summary"]["nodes"]
    assert any(row["display_name"] == "Temperature" for row in rows)
