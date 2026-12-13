"""Headless ``opcua-wb-write`` end to end against the demo server."""

from __future__ import annotations

import asyncio
import json

from opcua_workbench import cli_write
from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.opcua.client_service import OpcUaService


def _argv(tmp_path, model, *extra: str) -> list[str]:
    return [
        "--endpoint",
        model.endpoint,
        "--trust-store",
        str(tmp_path / "trust.json"),
        "--node",
        model.node_ids["temperature"],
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


async def test_a_preview_sends_nothing(demo_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(cli_write.main, _argv(tmp_path, demo_model, "--value", "42.5"))

    assert code == 2  # a preview is a usage exit: nothing was sent
    captured = capsys.readouterr()
    assert "Preview:" in captured.out
    assert "Nothing was sent" in captured.err
    assert await _read_temperature(demo_model, tmp_path) == 21.5


async def test_a_confirmed_write_needs_the_master_enable(demo_model, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_write, "_master_enabled", lambda: False)
    code = await asyncio.to_thread(
        cli_write.main, _argv(tmp_path, demo_model, "--value", "42.5", "--confirm")
    )

    assert code == 2
    assert "Allow guarded operations" in capsys.readouterr().err
    assert await _read_temperature(demo_model, tmp_path) == 21.5


async def test_a_confirmed_write_sends_once_and_reads_back(demo_model, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_write, "_master_enabled", lambda: True)
    code = await asyncio.to_thread(
        cli_write.main, _argv(tmp_path, demo_model, "--value", "42.5", "--confirm", "--json")
    )

    assert code == 0, capsys.readouterr().err
    document = json.loads(capsys.readouterr().out)
    assert document["format"] == "opcua-wb-write"
    assert document["status"] == "passed"
    assert document["write"]["sent"] is True
    assert document["write"]["read_back_value"] == "42.5"
    assert document["write"]["previous_value"] == "21.5"
    assert document["restore"] is None
    assert await _read_temperature(demo_model, tmp_path) == 42.5


async def test_a_restore_writes_the_previous_value_back(demo_model, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_write, "_master_enabled", lambda: True)
    code = await asyncio.to_thread(
        cli_write.main,
        _argv(tmp_path, demo_model, "--value", "42.5", "--confirm", "--restore", "--json"),
    )

    assert code == 0, capsys.readouterr().err
    document = json.loads(capsys.readouterr().out)
    assert document["restore"] is not None
    assert document["restore"]["read_back_value"] == "21.5"
    # The device ends where it started: one write, one restore, no retry.
    assert await _read_temperature(demo_model, tmp_path) == 21.5


async def test_a_value_the_type_cannot_parse_is_refused(demo_model, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_write, "_master_enabled", lambda: True)
    code = await asyncio.to_thread(
        cli_write.main, _argv(tmp_path, demo_model, "--value", "not-a-number", "--confirm")
    )

    assert code == 2
    assert "Refused:" in capsys.readouterr().err
    assert await _read_temperature(demo_model, tmp_path) == 21.5


def test_the_guarded_options_are_documented() -> None:
    text = cli_write.build_parser().format_help()
    for flag in ("--confirm", "--restore", "--json"):
        assert flag in text
    assert "Allow guarded operations" in text
