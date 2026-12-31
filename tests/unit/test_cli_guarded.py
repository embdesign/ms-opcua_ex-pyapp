"""The guard and the flags of the device-changing headless commands (no network)."""

from __future__ import annotations

import argparse
import json

import pytest

from opcua_workbench import cli, cli_file, cli_nodes, cli_sequence, cli_write
from opcua_workbench.config import AppSettings
from opcua_workbench.operator_text import GUARDED_SETTING_NAME
from opcua_workbench.sequence_document import SEQUENCE_FORMAT, SEQUENCE_VERSION

ENDPOINT = "opc.tcp://127.0.0.1:4840"


def _guard_args(*extra: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="opcua-wb-test")
    cli.add_guard_argument(parser)
    cli.add_connection_arguments(parser)
    return parser.parse_args(["--endpoint", ENDPOINT, *extra])


def _set_guard(monkeypatch, tmp_path, enabled: bool) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    settings = AppSettings.load()
    settings.guarded_operations_enabled = enabled
    settings.save()


# -- the guard --------------------------------------------------------------


def test_a_send_needs_confirmation_and_the_master_enable(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    with pytest.raises(cli.CliError) as both:
        cli.require_guard(_guard_args())
    assert "--confirm" in str(both.value)
    assert GUARDED_SETTING_NAME in str(both.value)
    assert "nothing was sent" in str(both.value)

    with pytest.raises(cli.CliError) as setting:
        cli.require_guard(_guard_args("--confirm"))
    assert GUARDED_SETTING_NAME in str(setting.value)
    assert "--confirm" not in str(setting.value)

    _set_guard(monkeypatch, tmp_path, True)
    with pytest.raises(cli.CliError) as confirm:
        cli.require_guard(_guard_args())
    assert "--confirm" in str(confirm.value)
    assert GUARDED_SETTING_NAME not in str(confirm.value)


def test_the_guard_names_the_authority_it_grants(monkeypatch, tmp_path) -> None:
    _set_guard(monkeypatch, tmp_path, True)
    authority = cli.require_guard(_guard_args("--confirm"))
    assert authority.source == "cli:--confirm"
    assert ENDPOINT in authority.detail


# -- opcua-wb-write flags ---------------------------------------------------


def _write_args(*extra: str) -> argparse.Namespace:
    parser = cli_write.build_parser()
    endpoint = [] if "--endpoint" in extra else ["--endpoint", ENDPOINT]
    return parser.parse_args([*endpoint, *extra])


def test_the_write_kind_is_chosen_by_the_flags() -> None:
    assert cli_write.kind_from_args(_write_args("--node", "ns=2;s=A", "--value", "1.5")) == "value"
    assert (
        cli_write.kind_from_args(
            _write_args("--node", "ns=2;s=A", "--metadata", "Description", "--value", "txt")
        )
        == "metadata"
    )
    assert (
        cli_write.kind_from_args(_write_args("--node", "ns=2;s=A", "--restore", "1.0"))
        == "restore"
    )
    assert (
        cli_write.kind_from_args(
            _write_args("--object", "ns=2;s=A", "--method", "ns=2;s=M", "--argument", "1")
        )
        == "call"
    )


def test_a_mixed_or_incomplete_write_request_is_refused_by_name() -> None:
    with pytest.raises(cli.CliError, match="--object is only used"):
        cli_write.kind_from_args(_write_args("--object", "ns=2;s=A"))
    with pytest.raises(cli.CliError, match="--object and --method"):
        cli_write.kind_from_args(_write_args("--method", "ns=2;s=M"))
    with pytest.raises(cli.CliError, match="cannot be combined"):
        cli_write.kind_from_args(
            _write_args("--node", "ns=2;s=A", "--method", "ns=2;s=M", "--value", "1")
        )
    with pytest.raises(cli.CliError, match="--method cannot be combined"):
        cli_write.kind_from_args(
            _write_args("--object", "ns=2;s=A", "--method", "ns=2;s=M", "--restore", "1")
        )
    with pytest.raises(cli.CliError, match="only used together with --method"):
        cli_write.kind_from_args(_write_args("--object", "ns=2;s=A", "--value", "1"))
    with pytest.raises(cli.CliError, match="Name --node"):
        cli_write.kind_from_args(_write_args())
    with pytest.raises(cli.CliError, match="--restore and --metadata"):
        cli_write.kind_from_args(
            _write_args("--node", "ns=2;s=A", "--restore", "1", "--metadata", "Description")
        )
    with pytest.raises(cli.CliError, match="needs --value"):
        cli_write.kind_from_args(_write_args("--node", "ns=2;s=A", "--metadata", "Description"))
    with pytest.raises(cli.CliError, match="needs --value"):
        cli_write.kind_from_args(_write_args("--node", "ns=2;s=A"))


def test_the_write_parser_defaults_to_a_preview_without_confirmation() -> None:
    args = _write_args("--node", "ns=2;s=A", "--value", "1")
    assert args.confirm is False
    assert args.argument == []


# -- opcua-wb-nodes flags ---------------------------------------------------


def test_nodes_needs_either_add_or_delete_and_the_add_target() -> None:
    parser = cli_nodes.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--endpoint", ENDPOINT])
    with pytest.raises(SystemExit):
        parser.parse_args(["--endpoint", ENDPOINT, "--add", "--delete", "ns=2;s=A"])
    args = parser.parse_args(["--endpoint", ENDPOINT, "--add"])
    with pytest.raises(cli.CliError) as missing:
        cli_nodes.check_add_arguments(args)
    assert "--parent" in str(missing.value) and "--browse-name" in str(missing.value)
    args = parser.parse_args(
        ["--endpoint", ENDPOINT, "--add", "--parent", "ns=2;s=Line1", "--browse-name", "V"]
    )
    cli_nodes.check_add_arguments(args)
    assert args.node_class == "Object"


# -- opcua-wb-file flags ----------------------------------------------------


def test_the_file_parser_reads_by_default_and_writes_with_input() -> None:
    parser = cli_file.build_parser()
    args = parser.parse_args(["--endpoint", ENDPOINT, "--object", "ns=2;s=DeviceFile"])
    assert args.input is None and args.output is None and args.confirm is False
    with pytest.raises(SystemExit):
        parser.parse_args(["--endpoint", ENDPOINT])


async def test_a_file_input_must_exist_and_be_utf8_text(tmp_path) -> None:
    with pytest.raises(cli.CliError) as missing:
        cli_file._read_input_text(str(tmp_path / "nope.txt"))
    assert "nope.txt" in str(missing.value)

    binary = tmp_path / "blob.bin"
    binary.write_bytes(b"\xff\xfe\x00\x01")
    with pytest.raises(cli.CliError) as not_text:
        cli_file._read_input_text(str(binary))
    assert "not UTF-8" in str(not_text.value)

    text = tmp_path / "upload.txt"
    text.write_text("device=demo\n", encoding="utf-8")
    assert cli_file._read_input_text(str(text)) == "device=demo\n"


async def test_a_read_and_a_write_cannot_be_combined(tmp_path) -> None:
    args = cli_file.build_parser().parse_args(
        [
            "--endpoint",
            ENDPOINT,
            "--object",
            "ns=2;s=DeviceFile",
            "--input",
            str(tmp_path / "a.txt"),
            "--output",
            str(tmp_path / "b.txt"),
        ]
    )
    with pytest.raises(cli.CliError) as both:
        await cli_file.run(args)
    assert "--output" in str(both.value) and "--input" in str(both.value)


# -- opcua-wb-sequence flags ------------------------------------------------


def _sequence_document() -> dict:
    return {
        "format": SEQUENCE_FORMAT,
        "version": SEQUENCE_VERSION,
        "name": "cli demo",
        "inputs": {"level": "12.5"},
        "steps": [
            {"kind": "write", "id": "set", "node_id": "ns=2;s=Setpoint", "value": "${level}"},
            {"kind": "delay", "id": "wait", "seconds": 0.05},
        ],
    }


def test_named_inputs_parse_and_a_malformed_one_is_refused() -> None:
    parser = cli_sequence.build_parser()
    args = parser.parse_args(["--document", "s.json", "--input", "level=13.0", "--input", "a=b=c"])
    assert cli_sequence.inputs_from_args(args) == {"level": "13.0", "a": "b=c"}
    bad = parser.parse_args(["--document", "s.json", "--input", "just-a-name"])
    with pytest.raises(cli.CliError, match="NAME=VALUE"):
        cli_sequence.inputs_from_args(bad)


def test_the_sequence_endpoint_is_optional_for_a_dry_run() -> None:
    no_endpoint = cli_sequence.build_parser().parse_args(["--document", "s.json", "--dry-run"])
    assert no_endpoint.endpoint is None
    with_endpoint = cli_sequence.build_parser().parse_args(
        ["--endpoint", ENDPOINT, "--document", "s.json"]
    )
    assert with_endpoint.dry_run is False


def test_a_dry_run_needs_no_session_and_sends_nothing(tmp_path, capsys) -> None:
    path = tmp_path / "seq.json"
    path.write_text(json.dumps(_sequence_document()), encoding="utf-8")
    code = cli_sequence.main(["--document", str(path), "--dry-run"])
    assert code == cli.EXIT_OK
    output = capsys.readouterr().out
    assert "Sequence 'cli demo' (2 step(s)) would:" in output
    assert "ns=2;s=Setpoint" in output
    assert "A dry run sends nothing" in output


def test_a_missing_document_and_an_unknown_input_are_usage_refusals(tmp_path, capsys) -> None:
    missing = cli_sequence.main(["--document", str(tmp_path / "nope.json"), "--dry-run"])
    assert missing == cli.EXIT_USAGE
    assert "nope.json" in capsys.readouterr().err

    path = tmp_path / "seq.json"
    path.write_text(json.dumps(_sequence_document()), encoding="utf-8")
    unknown = cli_sequence.main(
        ["--document", str(path), "--input", "nope=1", "--dry-run"]
    )
    assert unknown == cli.EXIT_USAGE
    assert "nope" in capsys.readouterr().err


def test_a_run_without_an_endpoint_and_without_the_guard_is_refused(
    tmp_path, capsys, monkeypatch
) -> None:
    path = tmp_path / "seq.json"
    path.write_text(json.dumps(_sequence_document()), encoding="utf-8")
    no_endpoint = cli_sequence.main(["--document", str(path)])
    assert no_endpoint == cli.EXIT_USAGE
    assert "--endpoint" in capsys.readouterr().err

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    no_guard = cli_sequence.main(["--endpoint", ENDPOINT, "--document", str(path)])
    assert no_guard == cli.EXIT_USAGE
    assert GUARDED_SETTING_NAME in capsys.readouterr().err
