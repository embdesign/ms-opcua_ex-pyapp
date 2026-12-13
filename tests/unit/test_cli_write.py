"""Unit tests for the headless guarded write CLI (no network)."""

from __future__ import annotations

import json

import pytest

from opcua_workbench import cli_write
from opcua_workbench.cli import CliError
from opcua_workbench.opcua.write_service import RestoreOutcome, WriteOutcome, WriteResult

ENDPOINT = "opc.tcp://127.0.0.1:4840"


def _result(*, restore: bool = False) -> WriteResult:
    write = WriteOutcome(
        node_id="ns=2;s=Temperature",
        status="passed",
        detail="Wrote 42.5 and read it back.",
        previous_value="21.5",
        previous_known=True,
        new_value="42.5",
        read_back_value="42.5",
        read_back_status_code="Good",
        write_status_code="Good",
        sent=True,
    )
    restore_outcome = None
    if restore:
        restore_outcome = RestoreOutcome(
            node_id="ns=2;s=Temperature",
            status="passed",
            detail="Restored to 21.5.",
            written_value="21.5",
            read_back_value="21.5",
            read_back_status_code="Good",
            sent=True,
        )
    return WriteResult(write=write, restore=restore_outcome)


class _Inspection:
    ok = True
    detail = "would write 42.5 to ns=2;s=Temperature and read it back"
    preview = "42.5"
    data_type_label = "Double"
    value_rank = -1


def test_parser_defaults_preview_only() -> None:
    args = cli_write.build_parser().parse_args(
        ["--endpoint", ENDPOINT, "--node", "ns=2;s=Temperature", "--value", "42.5"]
    )
    assert args.confirm is False
    assert args.restore is False
    assert args.json is False


def test_a_write_needs_the_master_enable(monkeypatch) -> None:
    monkeypatch.setattr(cli_write, "_master_enabled", lambda: False)
    with pytest.raises(CliError, match="Allow guarded operations"):
        cli_write._require_master_enable()


def test_the_master_enable_lets_the_gate_pass(monkeypatch) -> None:
    monkeypatch.setattr(cli_write, "_master_enabled", lambda: True)
    cli_write._require_master_enable()  # must not raise


def test_the_document_is_versioned_and_carries_the_read_back() -> None:
    document = cli_write._write_document(_result())
    assert document["format"] == "opcua-wb-write"
    assert document["version"] == 1
    assert document["status"] == "passed"
    assert document["write"]["read_back_value"] == "42.5"
    assert document["write"]["previous_value"] == "21.5"
    assert document["restore"] is None


def test_the_document_includes_a_restore_when_present() -> None:
    document = cli_write._write_document(_result(restore=True))
    assert document["restore"] is not None
    assert document["restore"]["read_back_value"] == "21.5"
    assert document["restore"]["written_value"] == "21.5"


def test_json_output_round_trips(capsys) -> None:
    document = cli_write._write_document(_result(restore=True))
    print(json.dumps(document))
    payload = json.loads(capsys.readouterr().out)
    assert payload["write"]["node_id"] == "ns=2;s=Temperature"


def test_text_output_names_the_preview_and_read_back(capsys) -> None:
    cli_write._print_inspection(_Inspection())
    cli_write._print_result(cli_write._write_document(_result(restore=True)))
    out = capsys.readouterr().out
    assert "Preview:" in out
    assert "DataType: Double" in out
    assert "read back: 42.5" in out
    assert "Restore: passed" in out
