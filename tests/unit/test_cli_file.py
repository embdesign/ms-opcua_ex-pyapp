"""Unit tests for the headless device-file CLI (no network)."""

from __future__ import annotations

import json

import pytest

from opcua_workbench import cli_file
from opcua_workbench.defaults import MAX_FILE_TRANSFER_BYTES
from opcua_workbench.models import STATUS_PASSED, FileTransfer

ENDPOINT = "opc.tcp://127.0.0.1:4840"


def _transfer(*, direction: str = "download") -> FileTransfer:
    return FileTransfer(
        node_id="ns=2;s=DeviceConfig",
        direction=direction,
        status=STATUS_PASSED,
        size=29,
        chunks=1,
        sha256="ab" * 32,
        data=b"device=demo\nline=Line1\nspeed=1500\n" if direction == "download" else b"",
        read_back_bytes=29 if direction == "upload" else None,
        read_back_matches=True if direction == "upload" else None,
    )


def test_parser_requires_one_direction() -> None:
    with pytest.raises(SystemExit):
        cli_file.build_parser().parse_args(["--endpoint", ENDPOINT, "--node", "ns=2;s=DeviceConfig"])
    args = cli_file.build_parser().parse_args(
        ["--endpoint", ENDPOINT, "--node", "ns=2;s=DeviceConfig", "--output", "out.bin"]
    )
    assert args.input is None and args.output == "out.bin"
    assert args.confirm is False


class _FakeService:
    """Stands in for OpcUaService so the gate logic runs without a device."""

    instances: list[_FakeService] = []

    def __init__(self, *, trust_store=None) -> None:
        self.reads: list[str] = []
        self.writes: list[bytes] = []
        _FakeService.instances.append(self)

    async def connect(self, settings) -> None:
        self.connected = settings.endpoint_url

    async def shutdown(self) -> None:
        self.shutdown_called = True

    async def read_device_file(self, node_id, *, chunk_bytes=0, reference=""):
        self.reads.append(node_id)
        return _transfer(direction="download")

    async def write_device_file(self, node_id, data, *, reference="", chunk_bytes=0):
        self.writes.append(data)
        return _transfer(direction="upload")


@pytest.fixture
def fake_service(monkeypatch):
    _FakeService.instances = []
    monkeypatch.setattr(cli_file, "OpcUaService", _FakeService)
    return _FakeService


def test_a_read_needs_no_confirmation_and_no_master_enable(monkeypatch, fake_service, tmp_path) -> None:
    # A download stores nothing on the device: neither gate applies to it. With
    # the master enable off the read still runs and writes the file locally.
    monkeypatch.setattr(cli_file, "_master_enabled", lambda: False)
    out = tmp_path / "device.bin"
    code = cli_file.main(
        [
            "--endpoint",
            ENDPOINT,
            "--node",
            "ns=2;s=DeviceConfig",
            "--output",
            str(out),
            "--quiet",
        ]
    )
    assert code == 0
    assert out.read_bytes() == b"device=demo\nline=Line1\nspeed=1500\n"
    assert fake_service.instances[0].reads == ["ns=2;s=DeviceConfig"]


def test_an_upload_without_confirm_is_refused(capsys) -> None:
    code = cli_file.main(
        ["--endpoint", ENDPOINT, "--node", "ns=2;s=DeviceConfig", "--input", "in.bin"]
    )
    assert code == 2
    assert "--confirm" in capsys.readouterr().err


def test_an_upload_needs_the_master_enable(tmp_path, monkeypatch, capsys) -> None:
    payload = tmp_path / "in.bin"
    payload.write_bytes(b"device=demo\n")
    monkeypatch.setattr(cli_file, "_master_enabled", lambda: False)
    code = cli_file.main(
        ["--endpoint", ENDPOINT, "--node", "ns=2;s=DeviceConfig", "--input", str(payload), "--confirm"]
    )
    assert code == 2
    err = capsys.readouterr().err
    assert "Allow guarded operations" in err
    assert "guarded_operations_enabled" in err


def test_confirm_only_applies_to_an_input(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_file, "_master_enabled", lambda: True)
    code = cli_file.main(
        ["--endpoint", ENDPOINT, "--node", "ns=2;s=DeviceConfig", "--output", str(tmp_path / "o.bin"), "--confirm"]
    )
    assert code == 2
    assert "a read stores nothing" in capsys.readouterr().err


def test_an_empty_input_is_refused(tmp_path, monkeypatch, capsys) -> None:
    payload = tmp_path / "empty.bin"
    payload.write_bytes(b"")
    monkeypatch.setattr(cli_file, "_master_enabled", lambda: True)
    code = cli_file.main(
        ["--endpoint", ENDPOINT, "--node", "ns=2;s=DeviceConfig", "--input", str(payload), "--confirm"]
    )
    assert code == 2
    assert "is empty" in capsys.readouterr().err


def test_an_oversized_input_is_refused(tmp_path, monkeypatch, capsys) -> None:
    payload = tmp_path / "big.bin"
    payload.write_bytes(b"x" * (MAX_FILE_TRANSFER_BYTES + 1))
    monkeypatch.setattr(cli_file, "_master_enabled", lambda: True)
    code = cli_file.main(
        ["--endpoint", ENDPOINT, "--node", "ns=2;s=DeviceConfig", "--input", str(payload), "--confirm"]
    )
    assert code == 2
    assert "limit" in capsys.readouterr().err


def test_a_missing_input_file_is_refused(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_file, "_master_enabled", lambda: True)
    code = cli_file.main(
        [
            "--endpoint",
            ENDPOINT,
            "--node",
            "ns=2;s=DeviceConfig",
            "--input",
            str(tmp_path / "missing.bin"),
            "--confirm",
        ]
    )
    assert code == 2
    assert "Could not read" in capsys.readouterr().err


def test_the_json_document_is_versioned(capsys) -> None:
    cli_file._print_transfer(_transfer(), as_json=True, output="out.bin")
    payload = json.loads(capsys.readouterr().out)
    assert payload["format"] == "opcua-wb-file"
    assert payload["version"] == 1
    assert payload["output_file"] == "out.bin"
    assert payload["transfer"]["sha256"] == "ab" * 32
    assert "data" not in payload["transfer"]  # a payload never reaches a document


def test_the_text_output_names_the_digest_and_read_back(capsys) -> None:
    cli_file._print_transfer(_transfer(direction="upload"), as_json=False, output="")
    out = capsys.readouterr().out
    assert "Wrote 29 byte(s)" in out
    assert "sha256" in out
    assert "read back and equal" in out
