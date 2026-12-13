"""Unit tests for the ``opcua-wb-check`` argument rules and output (no server).

The headless twin of the Tests tab: a plain run is read-only, and the guarded
write/method-call checks need ``--include-writes``, at least one target,
``--confirm`` **and** the master enable (the ``_master_enabled()`` seam). These
tests cover both paths, the report documents and the parser defaults.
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
        "include_writes": False,
        "write": None,
        "restore": False,
        "call": None,
        "confirm": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


@pytest.fixture()
def master_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The persisted master enable, flipped on without touching a settings file."""
    monkeypatch.setattr(cli_check, "_master_enabled", lambda: True)


def test_a_read_only_configuration_has_no_targets() -> None:
    config = cli_check._config_from_args(_args())

    # A plain run never enables the guarded checks.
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


def test_a_guarded_run_needs_confirm_before_anything_else() -> None:
    with pytest.raises(CliError, match="--confirm"):
        cli_check._config_from_args(_args(include_writes=True, write=["ns=2;s=T=1"]))


def test_a_confirmed_guarded_run_is_accepted_with_the_master_enable(master_on: None) -> None:
    config = cli_check._config_from_args(_args(include_writes=True, confirm=True, write=["ns=2;s=T=1"]))
    assert config.allow_writes is True


def test_a_guarded_run_without_the_master_enable_names_the_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli_check, "_master_enabled", lambda: False)
    with pytest.raises(CliError, match="Allow guarded operations"):
        cli_check._config_from_args(_args(include_writes=True, confirm=True, write=["ns=2;s=T=1"]))


def test_write_and_call_only_apply_with_include_writes() -> None:
    with pytest.raises(CliError, match="only apply with --include-writes"):
        cli_check._config_from_args(_args(write=["ns=2;s=T=1"]))
    with pytest.raises(CliError, match="only apply with --include-writes"):
        cli_check._config_from_args(_args(call=["ns=2;s=M|ns=2;s=S"]))


def test_include_writes_needs_at_least_one_target(master_on: None) -> None:
    with pytest.raises(CliError, match="at least one --write or --call"):
        cli_check._config_from_args(_args(include_writes=True, confirm=True))


def test_confirm_only_applies_with_include_writes() -> None:
    with pytest.raises(CliError, match="--confirm only applies with --include-writes"):
        cli_check._config_from_args(_args(confirm=True))


def test_restore_only_applies_to_write_targets(master_on: None) -> None:
    with pytest.raises(CliError, match="--restore only applies to --write"):
        cli_check._config_from_args(
            _args(include_writes=True, confirm=True, call=["ns=2;s=M|ns=2;s=S"], restore=True)
        )


def test_a_write_target_splits_at_the_last_equals() -> None:
    target = cli_check._write_target("ns=2;s=Recipe=x=y")
    assert target.node_id == "ns=2;s=Recipe=x"
    assert target.value_text == "y"
    with pytest.raises(CliError, match="NODEID=VALUE"):
        cli_check._write_target("no-equals-here")


def test_a_method_call_parses_object_method_and_arguments() -> None:
    call = cli_check._method_call("ns=2;s=Motor|ns=2;s=Start|1450, 2")
    assert call.object_node_id == "ns=2;s=Motor"
    assert call.method_node_id == "ns=2;s=Start"
    assert call.arguments == ["1450", "2"]
    with pytest.raises(CliError, match="OBJECT\\|METHOD\\|ARGS"):
        cli_check._method_call("only-one-part")


def test_a_confirmed_guarded_run_builds_the_targets(master_on: None) -> None:
    config = cli_check._config_from_args(
        _args(
            include_writes=True,
            confirm=True,
            write=["ns=2;s=Temperature=33.5"],
            call=["ns=2;s=Motor|ns=2;s=Start|1450"],
            restore=True,
        )
    )

    assert config.allow_writes is True
    assert len(config.write_targets) == 1
    assert config.write_targets[0].node_id == "ns=2;s=Temperature"
    assert config.write_targets[0].value_text == "33.5"
    # --restore is one further verified write on every write target.
    assert config.write_targets[0].restore_previous_value is True
    assert len(config.method_calls) == 1
    assert config.method_calls[0].method_node_id == "ns=2;s=Start"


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
    # The guarded options exist but default to a read-only run.
    assert args.include_writes is False
    assert args.write is None
    assert args.call is None
    assert args.restore is False
    assert args.confirm is False
