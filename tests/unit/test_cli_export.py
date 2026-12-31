"""``opcua-wb-export`` scope and output flags (no network)."""

from __future__ import annotations

import argparse

import pytest

from opcua_workbench import cli, cli_export
from opcua_workbench.models import TraversalConfig

ENDPOINT = "opc.tcp://127.0.0.1:4840"


def _args(*extra: str) -> argparse.Namespace:
    return cli_export.build_parser().parse_args(["--endpoint", ENDPOINT, *extra])


def test_the_defaults_walk_from_objects_without_reading_values() -> None:
    config = cli_export.traversal_config_from_args(_args())
    assert isinstance(config, TraversalConfig)
    assert config.start_node_ids == ["i=85"]
    assert config.include_values is False
    assert config.include_description is False
    assert config.max_depth == 0


def test_every_scope_flag_reaches_the_config() -> None:
    config = cli_export.traversal_config_from_args(
        _args(
            "--node",
            "ns=2;s=Line1",
            "--node",
            "ns=2;s=Line2",
            "--max-nodes",
            "50",
            "--max-depth",
            "3",
            "--batch-size",
            "10",
            "--concurrency",
            "2",
            "--values",
            "--descriptions",
        )
    )
    assert config.start_node_ids == ["ns=2;s=Line1", "ns=2;s=Line2"]
    assert config.max_nodes == 50
    assert config.max_depth == 3
    assert config.batch_size == 10
    assert config.concurrency == 2
    assert config.include_values is True
    assert config.include_description is True


def test_the_output_suffix_chooses_the_document() -> None:
    assert cli_export.output_path_from_args(_args()).name == "127.0.0.1-4840.json"
    assert cli_export.output_path_from_args(_args("--output", "space.csv")).suffix == ".csv"
    assert cli_export.output_path_from_args(_args("--output", "space.xml")).suffix == ".xml"
    with pytest.raises(cli.CliError) as refused:
        cli_export.output_path_from_args(_args("--output", "space.txt"))
    assert ".txt" not in str(refused.value) or "space.txt" in str(refused.value)
    assert ".json" in str(refused.value) and ".csv" in str(refused.value)


def test_a_download_without_a_start_node_is_refused_before_connecting() -> None:
    with pytest.raises(cli.CliError) as refused:
        cli_export.traversal_config_from_args(_args("--node", "   "))
    assert "start node" in str(refused.value)
