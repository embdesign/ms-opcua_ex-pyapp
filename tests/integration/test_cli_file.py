"""Headless ``opcua-wb-file`` end to end against the demo ``FileType`` object."""

from __future__ import annotations

import asyncio
import json

from opcua_workbench import cli_file
from opcua_workbench.demo.demo_server import DEMO_FILE_CONTENT


def _argv(tmp_path, model, *extra: str) -> list[str]:
    return [
        "--endpoint",
        model.endpoint,
        "--trust-store",
        str(tmp_path / "trust.json"),
        "--node",
        model.node_ids["device_config"],
        "--quiet",
        *extra,
    ]


async def test_a_read_needs_no_confirmation_and_writes_the_local_file(
    demo_model, tmp_path, monkeypatch, capsys
) -> None:
    # A download stores nothing on the device: it runs even with the master enable off.
    monkeypatch.setattr(cli_file, "_master_enabled", lambda: False)
    out = tmp_path / "device.bin"
    code = await asyncio.to_thread(cli_file.main, _argv(tmp_path, demo_model, "--output", str(out)))

    assert code == 0, capsys.readouterr().err
    assert out.read_bytes() == DEMO_FILE_CONTENT


async def test_a_read_json_document_carries_the_digest(demo_model, tmp_path, capsys) -> None:
    out = tmp_path / "device.bin"
    code = await asyncio.to_thread(
        cli_file.main, _argv(tmp_path, demo_model, "--output", str(out), "--json")
    )

    assert code == 0, capsys.readouterr().err
    document = json.loads(capsys.readouterr().out)
    assert document["format"] == "opcua-wb-file"
    assert document["transfer"]["direction"] == "download"
    assert document["transfer"]["size"] == len(DEMO_FILE_CONTENT)
    assert len(document["transfer"]["sha256"]) == 64
    assert "data" not in document["transfer"]


async def test_an_upload_without_confirm_never_connects(demo_model, tmp_path, capsys) -> None:
    payload = tmp_path / "in.bin"
    payload.write_bytes(b"speed=900\n")
    code = await asyncio.to_thread(
        cli_file.main, _argv(tmp_path, demo_model, "--input", str(payload))
    )

    assert code == 2
    assert "--confirm" in capsys.readouterr().err


async def test_an_upload_needs_the_master_enable(demo_model, tmp_path, monkeypatch, capsys) -> None:
    payload = tmp_path / "in.bin"
    payload.write_bytes(b"speed=900\n")
    monkeypatch.setattr(cli_file, "_master_enabled", lambda: False)
    code = await asyncio.to_thread(
        cli_file.main, _argv(tmp_path, demo_model, "--input", str(payload), "--confirm")
    )

    assert code == 2
    assert "Allow guarded operations" in capsys.readouterr().err


async def test_a_confirmed_guarded_upload_replaces_the_file_and_reads_it_back(
    demo_model, tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli_file, "_master_enabled", lambda: True)
    payload = tmp_path / "in.bin"
    payload.write_bytes(b"speed=900\n" * 900)  # 9000 bytes -> two 8192-byte chunks
    code = await asyncio.to_thread(
        cli_file.main,
        _argv(tmp_path, demo_model, "--input", str(payload), "--confirm", "--json"),
    )

    assert code == 0, capsys.readouterr().err
    document = json.loads(capsys.readouterr().out)
    transfer = document["transfer"]
    assert transfer["direction"] == "upload"
    assert transfer["status"] == "passed"
    assert transfer["chunks"] == 2
    assert transfer["read_back_matches"] is True

    # Read it back through a fresh download to confirm the device really changed.
    out = tmp_path / "back.bin"
    assert (
        await asyncio.to_thread(cli_file.main, _argv(tmp_path, demo_model, "--output", str(out)))
        == 0
    )
    assert out.read_bytes() == b"speed=900\n" * 900


def test_the_guarded_options_are_documented() -> None:
    text = cli_file.build_parser().format_help()
    for flag in ("--input", "--output", "--confirm", "--chunk-bytes"):
        assert flag in text
    assert "Allow guarded operations" in text
