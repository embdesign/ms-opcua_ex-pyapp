"""Headless ``opcua-wb-sequence`` end to end against the demo server."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from opcua_workbench import cli_sequence
from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.opcua.client_service import OpcUaService

_EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
_DEMO_01 = str(_EXAMPLES / "demo-01-write-readback.opcua-sequence.json")


def _argv(tmp_path, model, *extra: str) -> list[str]:
    return [
        _DEMO_01,
        "--endpoint",
        model.endpoint,
        "--trust-store",
        str(tmp_path / "trust.json"),
        "--quiet",
        *extra,
    ]


async def _read_temperature(model, tmp_path) -> float:
    service = OpcUaService(trust_store=TrustStore(tmp_path / "verify.json"))
    await service.connect(ConnectionSettings(endpoint_url=model.endpoint))
    try:
        snapshot = await service.read_value(model.node_ids["temperature"])
        return float(snapshot.value)
    finally:
        await service.shutdown()


async def test_a_dry_run_sends_nothing_even_with_the_enable_off(
    demo_model, tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli_sequence, "_master_enabled", lambda: False)
    code = await asyncio.to_thread(cli_sequence.main, _argv(tmp_path, demo_model, "--dry-run"))

    assert code == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    assert "Dry run" in out
    assert "nothing was sent" in out.lower()
    assert await _read_temperature(demo_model, tmp_path) == 21.5


async def test_a_real_run_without_confirm_never_connects(demo_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(cli_sequence.main, _argv(tmp_path, demo_model))

    assert code == 2
    err = capsys.readouterr().err
    assert "--confirm" in err
    assert await _read_temperature(demo_model, tmp_path) == 21.5


async def test_a_real_run_needs_the_master_enable(demo_model, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_sequence, "_master_enabled", lambda: False)
    code = await asyncio.to_thread(cli_sequence.main, _argv(tmp_path, demo_model, "--confirm"))

    assert code == 2
    assert "Allow guarded operations" in capsys.readouterr().err
    assert await _read_temperature(demo_model, tmp_path) == 21.5


async def test_a_confirmed_guarded_run_writes_and_verifies(demo_model, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_sequence, "_master_enabled", lambda: True)
    code = await asyncio.to_thread(
        cli_sequence.main,
        _argv(tmp_path, demo_model, "--confirm", "--input", "temperature=42.5"),
    )

    assert code == 0, capsys.readouterr().err
    assert "passed" in capsys.readouterr().out.lower()
    assert await _read_temperature(demo_model, tmp_path) == 42.5


async def test_the_run_document_is_written_when_asked(demo_model, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_sequence, "_master_enabled", lambda: True)
    target = tmp_path / "run.json"
    code = await asyncio.to_thread(
        cli_sequence.main, _argv(tmp_path, demo_model, "--confirm", "--json", str(target))
    )

    assert code == 0
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["dry_run"] is False
    assert payload["status"] == "passed"
    assert payload["steps"]  # every step reported with its status


def test_the_guarded_options_are_documented() -> None:
    text = cli_sequence.build_parser().format_help()
    for flag in ("--dry-run", "--confirm", "--input"):
        assert flag in text
    assert "Allow guarded operations" in text
