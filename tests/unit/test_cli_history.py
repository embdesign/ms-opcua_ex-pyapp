"""Unit tests for the headless history CLI (no network)."""

from __future__ import annotations

import json
from datetime import UTC

import pytest

from opcua_workbench import cli_history
from opcua_workbench.cli import CliError
from opcua_workbench.models import HistoryResult, ValueSnapshot

ENDPOINT = "opc.tcp://127.0.0.1:4840"


def _result() -> HistoryResult:
    return HistoryResult(
        node_id="ns=2;s=Temperature",
        status="Good",
        historizing=True,
        values=[
            ValueSnapshot(value=21.5, status="Good", source_timestamp="2026-11-21T10:00:00.000Z"),
            ValueSnapshot(value=22.0, status="Good", source_timestamp="2026-11-21T10:00:01.000Z"),
        ],
    )


def test_parser_defaults_are_bounded_and_raw() -> None:
    args = cli_history.build_parser().parse_args(["--endpoint", ENDPOINT, "--node", "i=85"])
    assert args.max_values == 1_000
    assert args.aggregate is None
    assert args.processing_interval == 0.0
    assert args.json is False and args.csv is False


def test_parse_time_accepts_z_and_naive_values() -> None:
    assert cli_history._parse_time("2026-11-21T10:00:00Z", "--from").tzinfo == UTC
    assert cli_history._parse_time("2026-11-21T10:00:00", "--from").tzinfo == UTC
    assert cli_history._parse_time(None, "--from") is None
    with pytest.raises(CliError):
        cli_history._parse_time("yesterday", "--from")


def test_json_output_is_versioned(capsys) -> None:
    cli_history._print_result(_result(), as_json=True, as_csv=False)
    payload = json.loads(capsys.readouterr().out)
    assert payload["format"] == "opcua-wb-history"
    assert payload["version"] == 1
    assert payload["result"]["node_id"] == "ns=2;s=Temperature"
    assert len(payload["result"]["values"]) == 2


def test_csv_output_has_a_header_and_rows(capsys) -> None:
    cli_history._print_result(_result(), as_json=False, as_csv=True)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "source_timestamp,server_timestamp,status,variant_type,value"
    assert lines[1].startswith("2026-11-21T10:00:00.000Z,")
    assert lines[1].endswith(",21.5")


def test_text_output_starts_with_the_summary(capsys) -> None:
    cli_history._print_result(_result(), as_json=False, as_csv=False)
    lines = capsys.readouterr().out.splitlines()
    assert "2 value(s)" in lines[0]
    assert "21.5" in lines[1]


# -- guarded HistoryUpdate -------------------------------------------------


def _args(**overrides):
    base = {
        "update": None,
        "entry": None,
        "confirm": False,
        "start": None,
        "end": None,
        "csv": False,
        "sparkline": False,
        "node": "ns=2;s=Temperature",
    }
    base.update(overrides)
    return type("Args", (), base)()


@pytest.fixture
def master_on(monkeypatch):
    """Pretend the master enable is on so the argument-rule tests isolate the rules."""
    monkeypatch.setattr(cli_history, "_master_enabled", lambda: True)


def test_a_plain_read_stays_unguarded() -> None:
    # No --update: nothing to guard, and the read path is unaffected.
    assert cli_history._update_config(_args()) is None


def test_update_needs_a_confirmation(master_on) -> None:
    with pytest.raises(CliError, match="--confirm"):
        cli_history._update_config(_args(update="insert", entry=["2026-11-21T10:00:00Z=21.5"]))


def test_update_needs_the_master_enable(monkeypatch) -> None:
    monkeypatch.setattr(cli_history, "_master_enabled", lambda: False)
    with pytest.raises(CliError, match="Allow guarded operations"):
        cli_history._update_config(
            _args(update="insert", entry=["2026-11-21T10:00:00Z=21.5"], confirm=True)
        )


def test_entry_and_confirm_only_apply_with_an_update(master_on) -> None:
    with pytest.raises(CliError, match="only apply together"):
        cli_history._update_config(_args(entry=["2026-11-21T10:00:00Z=21.5"]))
    with pytest.raises(CliError, match="only apply together"):
        cli_history._update_config(_args(confirm=True))


def test_update_refuses_csv_and_sparkline(master_on) -> None:
    with pytest.raises(CliError, match="--csv/--sparkline"):
        cli_history._update_config(
            _args(update="insert", entry=["2026-11-21T10:00:00Z=21.5"], confirm=True, csv=True)
        )


def test_insert_needs_at_least_one_entry(master_on) -> None:
    with pytest.raises(CliError, match="at least one --entry"):
        cli_history._update_config(_args(update="insert", confirm=True))


def test_an_entry_must_be_iso_equals_value(master_on) -> None:
    with pytest.raises(CliError, match="ISO=VALUE"):
        cli_history._update_config(_args(update="insert", entry=["21.5"], confirm=True))


def test_delete_uses_the_range_not_entries(master_on) -> None:
    with pytest.raises(CliError, match="not --entry"):
        cli_history._update_config(
            _args(update="delete", entry=["2026-11-21T10:00:00Z=21.5"], confirm=True)
        )
    with pytest.raises(CliError, match="needs --from and --to"):
        cli_history._update_config(_args(update="delete", confirm=True))
    config = cli_history._update_config(
        _args(update="delete", start="2026-11-21T00:00:00Z", end="2026-11-22T00:00:00Z", confirm=True)
    )
    assert config is not None and config.action == "delete" and config.entries == []


def test_a_confirmed_insert_builds_one_bounded_config(master_on) -> None:
    config = cli_history._update_config(
        _args(update="insert", entry=["2026-11-21T10:00:00Z=21.5", "2026-11-21T10:00:01Z=22"], confirm=True)
    )
    assert config is not None
    assert config.action == "insert"
    assert config.node_id == "ns=2;s=Temperature"
    assert [entry.value_text for entry in config.entries] == ["21.5", "22"]


def test_the_update_document_is_versioned(capsys) -> None:
    from opcua_workbench.models import HistoryUpdateOutcome

    outcome = HistoryUpdateOutcome(
        action="insert", node_id="ns=2;s=Temperature", status="passed", sent=True, entries_sent=1
    )
    cli_history._print_update(outcome, as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["format"] == "opcua-wb-history-update"
    assert payload["version"] == 1
    assert payload["result"]["status"] == "passed"


