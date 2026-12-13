"""Unit tests for the headless guarded node CLI (no network)."""

from __future__ import annotations

import pytest

from opcua_workbench import cli_nodes
from opcua_workbench.cli import CliError

ENDPOINT = "opc.tcp://127.0.0.1:4840"


def _args(**overrides):
    base = {
        "create": None,
        "parent": None,
        "name": None,
        "display": None,
        "data_type": None,
        "value": None,
        "namespace": -1,
        "delete": None,
        "node": None,
        "attribute": None,
        "text": None,
        "confirm": False,
        "json": False,
    }
    base.update(overrides)
    return type("Args", (), base)()


def test_parser_defaults_change_nothing() -> None:
    args = cli_nodes.build_parser().parse_args(["--endpoint", ENDPOINT])
    assert args.confirm is False
    assert args.create is None and args.delete is None and args.attribute is None


def test_exactly_one_action_is_required() -> None:
    with pytest.raises(CliError, match="exactly one action"):
        cli_nodes._validate(_args())
    with pytest.raises(CliError, match="exactly one action"):
        cli_nodes._validate(_args(delete="ns=2;s=Line3", attribute="Description"))


def test_create_needs_a_parent_and_a_name() -> None:
    with pytest.raises(CliError, match="--parent and --name"):
        cli_nodes._validate(_args(create="Object"))
    assert cli_nodes._validate(_args(create="Object", parent="i=85", name="Line3")) == "create"


def test_create_refuses_the_attribute_fields() -> None:
    with pytest.raises(CliError, match="only apply with --attribute"):
        cli_nodes._validate(_args(create="Object", parent="i=85", name="Line3", text="x"))


def test_delete_takes_only_a_node_id() -> None:
    with pytest.raises(CliError, match="only the NodeId"):
        cli_nodes._validate(_args(delete="ns=2;s=Line3", name="extra"))
    assert cli_nodes._validate(_args(delete="ns=2;s=Line3")) == "delete"


def test_attribute_needs_a_node_and_text() -> None:
    with pytest.raises(CliError, match="--node and --text"):
        cli_nodes._validate(_args(attribute="Description"))
    assert (
        cli_nodes._validate(_args(attribute="Description", node="ns=2;s=Line3", text="Line 3"))
        == "attribute"
    )


def test_a_bad_parent_node_id_is_a_usage_error() -> None:
    with pytest.raises(CliError, match="--parent"):
        cli_nodes._validate(_args(create="Object", parent="not-a-node-id", name="Line3"))
    with pytest.raises(CliError, match="--delete"):
        cli_nodes._validate(_args(delete="not-a-node-id"))
    with pytest.raises(CliError, match="--node"):
        cli_nodes._validate(_args(attribute="Description", node="not-a-node-id", text="x"))


@pytest.fixture
def master_on(monkeypatch):
    monkeypatch.setattr(cli_nodes, "_master_enabled", lambda: True)


def test_an_unconfirmed_change_is_refused_before_the_master_enable(master_on, capsys) -> None:
    # --confirm is checked first: even with the master enable on, the refusal
    # names --confirm and never reaches the setting.
    code = cli_nodes.main(["--endpoint", ENDPOINT, "--delete", "ns=2;s=Line3"])
    assert code == 2
    err = capsys.readouterr().err
    assert "--confirm" in err
    assert "Allow guarded operations" not in err


def test_a_confirmed_change_still_needs_the_master_enable(monkeypatch) -> None:
    monkeypatch.setattr(cli_nodes, "_master_enabled", lambda: False)
    with pytest.raises(CliError, match="Allow guarded operations"):
        cli_nodes._require_master_enable("delete")


def test_the_master_enable_lets_the_gate_pass(monkeypatch) -> None:
    monkeypatch.setattr(cli_nodes, "_master_enabled", lambda: True)
    cli_nodes._require_master_enable("create")  # must not raise


def test_an_unconfirmed_run_exits_with_a_usage_code(capsys) -> None:
    code = cli_nodes.main(["--endpoint", ENDPOINT, "--delete", "ns=2;s=Line3"])
    captured = capsys.readouterr()
    assert code == 2
    assert "--confirm" in captured.err
    assert captured.out == ""


def test_a_confirmed_unguarded_run_names_the_setting(monkeypatch, capsys) -> None:
    # The refusal is the master-enable gate, so pin it off: a GUI test earlier in
    # the full-suite process may have persisted the enable into the shared config.
    monkeypatch.setattr(cli_nodes, "_master_enabled", lambda: False)
    code = cli_nodes.main(["--endpoint", ENDPOINT, "--delete", "ns=2;s=Line3", "--confirm"])
    assert code == 2
    err = capsys.readouterr().err
    assert "Allow guarded operations" in err
    assert "guarded_operations_enabled" in err
