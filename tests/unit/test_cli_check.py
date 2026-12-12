"""Unit tests for the ``opcua-wb-check`` argument rules and output (no server).

The headless twin of the Tests tab is read-only in this phase: it never enables
writes and never fills guarded targets, so these tests cover the read-only
configuration, the report documents and the parser defaults.
"""

from __future__ import annotations

import argparse
import json

import pytest

from opcua_workbench import cli_check
from opcua_workbench.cli import CliError
from opcua_workbench.models import TestCheck, TestRun


def _args(**overrides):
    base = {
        "root": "i=85",
        "variable": None,
        "publishing_interval": 500.0,
        "sampling_interval": 250.0,
        "notification_wait": 3.0,
        "latency_samples": 5,
        "include_recovery": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def test_a_read_only_configuration_has_no_targets() -> None:
    config = cli_check._config_from_args(_args())

    # The guarded options arrive with the write phase; this command can never
    # enable them.
    assert config.allow_writes is False
    assert config.write_targets == []
    assert config.method_calls == []
    assert config.root_node_id == "i=85"


def test_the_configuration_normalises_node_ids_and_carries_timing() -> None:
    config = cli_check._config_from_args(
        _args(root="ns=2;i=42", variable="i=7", include_recovery=True, latency_samples=9)
    )

    assert config.root_node_id == "ns=2;i=42"
    assert config.variable_node_id == "i=7"
    assert config.include_channel_recovery is True
    assert config.latency_samples == 9
    assert config.publishing_interval_ms == 500.0


def test_json_output_is_versioned_and_names_every_check(capsys) -> None:
    run = TestRun(endpoint_url="opc.tcp://x:4840")
    run.checks = [
        TestCheck(id="endpoint_discovery", name="Endpoint discovery", category="env", status="passed"),
        TestCheck(id="connection_recovery", name="Recovery", category="env", status="skipped"),
    ]

    cli_check._print_run(run, as_json=True)

    document = json.loads(capsys.readouterr().out)
    # The Tests tab's canonical document, not a second format for the CLI.
    assert document["format"] == "opcua-functional-test-report"
    assert "disclaimer" in document
    assert [entry["id"] for entry in document["results"]] == [
        "endpoint_discovery",
        "connection_recovery",
    ]


def test_text_output_marks_every_verdict(capsys) -> None:
    run = TestRun(endpoint_url="opc.tcp://x:4840")
    run.checks = [
        TestCheck(id="a.one", name="First", category="parser", status="passed"),
        TestCheck(id="b.two", name="Second", category="parser", status="failed", detail="boom"),
    ]

    cli_check._print_run(run, as_json=False)

    out = capsys.readouterr().out
    assert "not official OPC UA certification" in out
    assert "ok    a.one" in out
    assert "FAIL  b.two" in out
    assert "boom" in out


def test_report_path_must_be_json_or_html(tmp_path) -> None:
    run = TestRun(endpoint_url="opc.tcp://x:4840")
    with pytest.raises(CliError, match="needs a .json or .html path"):
        cli_check._write_report(run, str(tmp_path / "report.txt"))


def test_parser_defaults_are_read_only() -> None:
    args = cli_check.build_parser().parse_args(["--endpoint", "opc.tcp://x:4840"])

    assert args.root == "i=85"
    assert args.include_recovery is False
    assert args.report is None
    # The guarded options do not exist yet: a write phase adds them.
    for flag in ("--include-writes", "--write", "--call", "--restore", "--confirm"):
        with pytest.raises(SystemExit):
            cli_check.build_parser().parse_args(["--endpoint", "opc.tcp://x:4840", flag])
