"""NodeSet2 export of a real download, read back without a server."""

from __future__ import annotations

from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.exporters import load_snapshot_file, write_nodeset2
from opcua_workbench.models import TraversalConfig
from opcua_workbench.opcua import WorkbenchService


async def test_a_download_round_trips_through_nodeset2(tmp_path, demo_model) -> None:
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    try:
        await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
        config = TraversalConfig(
            start_node_ids=["ns=2;s=Line1"], max_nodes=50, include_description=True
        )
        space = await service.download(config)
        assert space.node_count > 0

        target = tmp_path / "line1.xml"
        write_nodeset2(target, space)
        loaded = load_snapshot_file(target)

        assert set(loaded.nodes) == set(space.nodes)
        for node_id, record in space.nodes.items():
            assert loaded.nodes[node_id].node_class == record.node_class
            assert loaded.nodes[node_id].display_name == record.display_name
            assert loaded.nodes[node_id].description == record.description

        # Every edge between two snapshot nodes survives, with its reference type.
        expected = [
            (edge.source, edge.target, edge.reference_type)
            for edge in space.edges
            if edge.target in space.nodes
        ]
        actual = [
            (edge.source, edge.target, edge.reference_type)
            for edge in loaded.edges
            if edge.target in loaded.nodes
        ]
        assert sorted(actual) == sorted(expected)
        assert loaded.endpoint_url == ""  # a NodeSet2 document names no endpoint
    finally:
        await service.shutdown()


async def test_a_nodeset2_side_is_comparable_with_itself(tmp_path, demo_model) -> None:
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    try:
        await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
        space = await service.download(TraversalConfig(start_node_ids=["ns=2;s=Line1"], max_nodes=50))
        target = tmp_path / "line1.xml"
        write_nodeset2(target, space)
        loaded = load_snapshot_file(target)

        from opcua_workbench.compare import compare_address_spaces  # local import keeps the test short
        from opcua_workbench.models import ComparisonConfig

        result = compare_address_spaces(space, loaded, ComparisonConfig())
        assert result.changed == 0
        assert result.missing == 0
        assert result.extra == 0
    finally:
        await service.shutdown()
