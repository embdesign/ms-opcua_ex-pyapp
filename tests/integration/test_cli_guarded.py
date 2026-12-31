"""The guarded headless commands end to end against the demo server."""

from __future__ import annotations

import asyncio
import json

from opcua_workbench import cli, cli_file, cli_nodes, cli_read, cli_sequence, cli_write
from opcua_workbench.config import AppSettings
from opcua_workbench.demo.demo_server import DEMO_PASSWORD, DEMO_USERNAME
from opcua_workbench.operator_text import GUARDED_SETTING_NAME
from opcua_workbench.sequence_document import SEQUENCE_FORMAT, SEQUENCE_VERSION

SETPOINT = "ns=2;s=Setpoint"


def _enable_guard(monkeypatch, tmp_path, enabled: bool = True) -> None:
    """Point the per-user profile at a temp directory and set the master enable."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    settings = AppSettings.load()
    settings.guarded_operations_enabled = enabled
    settings.save()


def _argv(tmp_path, demo_model, *extra: str) -> list[str]:
    return [
        "--endpoint",
        demo_model.endpoint,
        "--trust-store",
        str(tmp_path / "trust.json"),
        "--quiet",
        *extra,
    ]


def _admin_argv(tmp_path, demo_model, monkeypatch, *extra: str) -> list[str]:
    monkeypatch.setenv("TEST_WB_PASSWORD", DEMO_PASSWORD)
    return _argv(
        tmp_path,
        demo_model,
        "--user",
        DEMO_USERNAME,
        "--password-env",
        "TEST_WB_PASSWORD",
        *extra,
    )


async def _value(service, node_id: str = SETPOINT) -> float:
    details = await service.read_node_details(node_id)
    return float(details.value_text)


async def test_a_preview_sends_nothing_and_the_guard_refuses_without_the_setting(
    demo_model, tmp_path, capsys, monkeypatch
) -> None:
    _enable_guard(monkeypatch, tmp_path, enabled=False)
    preview = await asyncio.to_thread(
        cli_write.main, _argv(tmp_path, demo_model, "--node", SETPOINT, "--value", "12.5")
    )
    assert preview == cli.EXIT_OK
    assert "Preview only: nothing was sent" in capsys.readouterr().out

    refused = await asyncio.to_thread(
        cli_write.main,
        _argv(tmp_path, demo_model, "--node", SETPOINT, "--value", "12.5", "--confirm"),
    )
    assert refused == cli.EXIT_USAGE
    assert GUARDED_SETTING_NAME in capsys.readouterr().err

    read = await asyncio.to_thread(cli_read.main, _argv(tmp_path, demo_model, "--node", SETPOINT))
    assert read == cli.EXIT_OK
    assert "Value: 10.0 [Good]" in capsys.readouterr().out


async def test_a_confirmed_write_call_and_restore_go_through_the_one_write_path(
    demo_model, tmp_path, capsys, monkeypatch
) -> None:
    _enable_guard(monkeypatch, tmp_path)
    written = await asyncio.to_thread(
        cli_write.main,
        _argv(
            tmp_path, demo_model, "--node", SETPOINT, "--value", "12.5", "--confirm", "--json"
        ),
    )
    assert written == cli.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["kind"] == "value"
    assert payload["sent"] is True
    assert payload["result"]["outcome"] == "written"
    assert payload["result"]["read_back_text"] == "12.5"
    assert payload["result"]["authority"].startswith("cli:--confirm")

    restored = await asyncio.to_thread(
        cli_write.main,
        _argv(tmp_path, demo_model, "--node", SETPOINT, "--restore", "10.0", "--confirm"),
    )
    assert restored == cli.EXIT_OK
    output = capsys.readouterr().out
    assert "Restore ns=2;s=Setpoint to '10.0'" in output
    assert "read back 10.0" in output

    called = await asyncio.to_thread(
        cli_write.main,
        _argv(
            tmp_path,
            demo_model,
            "--object",
            "ns=2;s=Line1",
            "--method",
            "ns=2;s=AddToSetpoint",
            "--argument",
            "1.5",
            "--confirm",
        ),
    )
    assert called == cli.EXIT_OK
    assert "outputs 11.5" in capsys.readouterr().out


async def test_metadata_and_node_management_need_the_demo_admin_user(
    demo_model, tmp_path, capsys, monkeypatch
) -> None:
    _enable_guard(monkeypatch, tmp_path)
    refused = await asyncio.to_thread(
        cli_write.main,
        _argv(
            tmp_path,
            demo_model,
            "--node",
            "ns=2;s=Line1",
            "--metadata",
            "Description",
            "--value",
            "anonymous cannot",
            "--confirm",
        ),
    )
    assert refused == cli.EXIT_FAILED
    assert "BadUserAccessDenied" in capsys.readouterr().out

    metadata = await asyncio.to_thread(
        cli_write.main,
        _admin_argv(
            tmp_path,
            demo_model,
            monkeypatch,
            "--node",
            "ns=2;s=Line1",
            "--metadata",
            "Description",
            "--value",
            "cli description",
            "--confirm",
        ),
    )
    assert metadata == cli.EXIT_OK
    assert "written and read back" in capsys.readouterr().out

    added = await asyncio.to_thread(
        cli_nodes.main,
        _admin_argv(
            tmp_path,
            demo_model,
            monkeypatch,
            "--add",
            "--parent",
            "ns=2;s=Line1",
            "--browse-name",
            "Valve",
            "--node-class",
            "Variable",
            "--node-id",
            "ns=2;s=Valve",
            "--value",
            "3.25",
            "--confirm",
        ),
    )
    assert added == cli.EXIT_OK
    assert "server returned ns=2;s=Valve" in capsys.readouterr().out

    listed = await asyncio.to_thread(
        cli_read.main, _argv(tmp_path, demo_model, "--node", "ns=2;s=Valve")
    )
    assert listed == cli.EXIT_OK
    assert "Value: 3.25 [Good]" in capsys.readouterr().out

    deleted = await asyncio.to_thread(
        cli_nodes.main,
        _admin_argv(tmp_path, demo_model, monkeypatch, "--delete", "ns=2;s=Valve", "--confirm"),
    )
    assert deleted == cli.EXIT_OK
    assert "deleted" in capsys.readouterr().out

    again = await asyncio.to_thread(
        cli_nodes.main,
        _admin_argv(tmp_path, demo_model, monkeypatch, "--delete", "ns=2;s=Valve", "--confirm"),
    )
    assert again == cli.EXIT_USAGE
    assert "could not be read" in capsys.readouterr().out


async def test_a_device_file_read_is_unguarded_and_a_write_needs_the_guard(
    demo_model, tmp_path, capsys, monkeypatch
) -> None:
    _enable_guard(monkeypatch, tmp_path, enabled=False)
    read = await asyncio.to_thread(
        cli_file.main, _argv(tmp_path, demo_model, "--object", "ns=2;s=DeviceFile")
    )
    assert read == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "device=demo" in captured.out
    assert "read from the device" in captured.err

    upload = tmp_path / "upload.txt"
    upload.write_text("device=demo\nline=Line9\n", encoding="utf-8")
    refused = await asyncio.to_thread(
        cli_file.main,
        _argv(
            tmp_path, demo_model, "--object", "ns=2;s=DeviceFile", "--input", str(upload), "--confirm"
        ),
    )
    assert refused == cli.EXIT_USAGE
    assert GUARDED_SETTING_NAME in capsys.readouterr().err
    assert demo_model.device_file.data == b"device=demo\nline=Line1\nspeed=1500\n"

    _enable_guard(monkeypatch, tmp_path)
    written = await asyncio.to_thread(
        cli_file.main,
        _argv(
            tmp_path, demo_model, "--object", "ns=2;s=DeviceFile", "--input", str(upload), "--confirm"
        ),
    )
    assert written == cli.EXIT_OK
    assert "read back and equal" in capsys.readouterr().out
    assert demo_model.device_file.data == b"device=demo\nline=Line9\n"

    binary = tmp_path / "blob.bin"
    binary.write_bytes(b"\xff\xfe")
    not_text = await asyncio.to_thread(
        cli_file.main,
        _argv(
            tmp_path, demo_model, "--object", "ns=2;s=DeviceFile", "--input", str(binary), "--confirm"
        ),
    )
    assert not_text == cli.EXIT_USAGE
    assert "not UTF-8" in capsys.readouterr().err
    assert demo_model.device_file.data == b"device=demo\nline=Line9\n"


async def test_a_sequence_dry_run_sends_nothing_and_a_run_needs_the_guard(
    demo_model, tmp_path, capsys, monkeypatch
) -> None:
    document = tmp_path / "seq.json"
    document.write_text(
        json.dumps(
            {
                "format": SEQUENCE_FORMAT,
                "version": SEQUENCE_VERSION,
                "name": "cli demo",
                "inputs": {"level": "13.0"},
                "steps": [
                    {"kind": "write", "id": "set", "node_id": SETPOINT, "value": "${level}"},
                    {"kind": "expect", "id": "check", "node_id": SETPOINT, "expected": "${level}"},
                ],
            }
        ),
        encoding="utf-8",
    )
    dry = await asyncio.to_thread(cli_sequence.main, ["--document", str(document), "--dry-run"])
    assert dry == cli.EXIT_OK
    assert "Sequence 'cli demo' (2 step(s)) would:" in capsys.readouterr().out

    _enable_guard(monkeypatch, tmp_path, enabled=False)
    refused = await asyncio.to_thread(
        cli_sequence.main, _argv(tmp_path, demo_model, "--document", str(document), "--confirm")
    )
    assert refused == cli.EXIT_USAGE
    assert GUARDED_SETTING_NAME in capsys.readouterr().err

    _enable_guard(monkeypatch, tmp_path)
    ran = await asyncio.to_thread(
        cli_sequence.main,
        _argv(
            tmp_path,
            demo_model,
            "--document",
            str(document),
            "--input",
            "level=14.5",
            "--confirm",
            "--json",
        ),
    )
    assert ran == cli.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "run"
    assert payload["ok"] is True
    assert [step["status"] for step in payload["steps"]] == ["passed", "passed"]
