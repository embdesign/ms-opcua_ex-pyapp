"""Unit tests for the headless sequence CLI (no network)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from opcua_workbench import cli_sequence
from opcua_workbench.cli import CliError
from opcua_workbench.models import STATUS_PASSED, SequenceRun

ENDPOINT = "opc.tcp://127.0.0.1:4840"
_EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def test_parse_inputs_splits_at_the_first_equals() -> None:
    # The name is stripped, the value keeps its text (it may be meaningful).
    assert cli_sequence.parse_inputs(["setpoint=21.5", "name = Line 3 "]) == {
        "setpoint": "21.5",
        "name": " Line 3 ",
    }


def test_parse_inputs_refuses_a_missing_pair() -> None:
    with pytest.raises(CliError, match="NAME=VALUE"):
        cli_sequence.parse_inputs(["novalue"])
    with pytest.raises(CliError, match="NAME=VALUE"):
        cli_sequence.parse_inputs(["=42"])


def test_parser_defaults_to_a_guarded_real_run() -> None:
    args = cli_sequence.build_parser().parse_args(
        ["doc.opcua-sequence.json", "--endpoint", ENDPOINT]
    )
    assert args.dry_run is False
    assert args.confirm is False
    assert args.input == []


class _FakeService:
    """Stands in for OpcUaService so the gate logic runs without a device."""

    instances: list[_FakeService] = []

    def __init__(self, *, trust_store=None) -> None:
        self.runs: list[tuple[bool, dict]] = []
        _FakeService.instances.append(self)

    @property
    def endpoint_url(self) -> str:
        return ENDPOINT

    async def connect(self, settings) -> None:
        self.connected = settings.endpoint_url

    async def shutdown(self) -> None:
        self.shutdown_called = True

    async def run_sequence(self, sequence, *, inputs=None, dry_run=False, on_step=None):
        self.runs.append((dry_run, dict(inputs or {})))
        return SequenceRun(name=sequence.name, status=STATUS_PASSED, dry_run=dry_run)


@pytest.fixture
def fake_service(monkeypatch):
    _FakeService.instances = []
    monkeypatch.setattr(cli_sequence, "OpcUaService", _FakeService)
    return _FakeService


@pytest.fixture
def master_on(monkeypatch):
    monkeypatch.setattr(cli_sequence, "_master_enabled", lambda: True)


def _example(name: str = "demo-01-write-readback.opcua-sequence.json") -> str:
    return str(_EXAMPLES / name)


def test_a_dry_run_is_available_while_the_master_enable_is_off(monkeypatch, fake_service) -> None:
    monkeypatch.setattr(cli_sequence, "_master_enabled", lambda: False)
    code = cli_sequence.main(
        [_example(), "--endpoint", ENDPOINT, "--dry-run", "--quiet"]
    )
    assert code == 0
    dry_run, _inputs = fake_service.instances[0].runs[0]
    assert dry_run is True


def test_a_real_run_without_confirm_is_refused(fake_service, capsys) -> None:
    code = cli_sequence.main([_example(), "--endpoint", ENDPOINT, "--quiet"])
    assert code == 2
    err = capsys.readouterr().err
    assert "--confirm" in err
    assert "--dry-run" in err
    assert fake_service.instances == []  # the refusal happens before any connection


def test_a_real_run_needs_the_master_enable(fake_service, monkeypatch, capsys) -> None:
    # Pin the gate off: a GUI test earlier in the full-suite process may have
    # persisted the enable into the shared config file.
    monkeypatch.setattr(cli_sequence, "_master_enabled", lambda: False)
    code = cli_sequence.main([_example(), "--endpoint", ENDPOINT, "--confirm", "--quiet"])
    assert code == 2
    err = capsys.readouterr().err
    assert "Allow guarded operations" in err
    assert "guarded_operations_enabled" in err
    assert fake_service.instances == []


def test_a_confirmed_guarded_run_sends_once(fake_service, master_on) -> None:
    code = cli_sequence.main(
        [_example(), "--endpoint", ENDPOINT, "--confirm", "--input", "setpoint=21.5", "--quiet"]
    )
    assert code == 0
    assert len(fake_service.instances) == 1
    dry_run, inputs = fake_service.instances[0].runs[0]
    assert dry_run is False
    assert inputs == {"setpoint": "21.5"}


def test_a_broken_document_is_a_usage_error(tmp_path, master_on, capsys) -> None:
    broken = tmp_path / "broken.opcua-sequence.json"
    broken.write_text("{not json", encoding="utf-8")
    code = cli_sequence.main([str(broken), "--endpoint", ENDPOINT, "--dry-run", "--quiet"])
    assert code == 2
    assert "not valid JSON" in capsys.readouterr().err


def test_a_foreign_format_is_refused(tmp_path, master_on, capsys) -> None:
    foreign = tmp_path / "other.json"
    foreign.write_text(json.dumps({"format": "opcua-explorer-sequence", "version": 1}), encoding="utf-8")
    code = cli_sequence.main([str(foreign), "--endpoint", ENDPOINT, "--dry-run", "--quiet"])
    assert code == 2
    assert "not an OPC UA Workbench sequence document" in capsys.readouterr().err


def test_the_run_can_be_written_as_json(tmp_path, fake_service, master_on) -> None:
    target = tmp_path / "run.json"
    code = cli_sequence.main(
        [_example(), "--endpoint", ENDPOINT, "--confirm", "--json", str(target), "--quiet"]
    )
    assert code == 0
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["dry_run"] is False
    assert payload["status"] == STATUS_PASSED
