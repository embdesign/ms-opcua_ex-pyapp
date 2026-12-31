"""No secret the client holds reaches a printed document or a saved log file."""

from __future__ import annotations

import asyncio
import logging

from opcua_workbench import cli, cli_read
from opcua_workbench.demo.demo_server import DEMO_PASSWORD, DEMO_USERNAME
from opcua_workbench.gui.log_dock import write_log_file
from opcua_workbench.logging_setup import LogBus, register_secret

SENTINEL = "s3cr3t-sentinel-int-7b41"


def _argv(demo_model, tmp_path, *extra: str) -> list[str]:
    return [
        "--endpoint",
        demo_model.endpoint,
        "--trust-store",
        str(tmp_path / "trust.json"),
        "--user",
        DEMO_USERNAME,
        "--node",
        "ns=2;s=Temperature",
        *extra,
    ]


async def test_a_headless_command_never_prints_the_password_it_used(
    demo_model, tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.setenv(cli.PASSWORD_ENV, DEMO_PASSWORD)
    code = await asyncio.to_thread(cli_read.main, _argv(demo_model, tmp_path))
    assert code == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "21.5" in captured.out, captured.err
    assert DEMO_PASSWORD not in captured.out
    assert DEMO_PASSWORD not in captured.err

    as_json = await asyncio.to_thread(cli_read.main, _argv(demo_model, tmp_path, "--json"))
    assert as_json == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "21.5" in captured.out
    assert DEMO_PASSWORD not in captured.out
    assert DEMO_PASSWORD not in captured.err


async def test_a_failed_login_never_prints_the_password_it_tried(
    demo_model, tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.setenv(cli.PASSWORD_ENV, SENTINEL)
    code = await asyncio.to_thread(cli_read.main, _argv(demo_model, tmp_path))
    assert code == cli.EXIT_FAILED
    captured = capsys.readouterr()
    assert captured.out == "" or SENTINEL not in captured.out
    assert SENTINEL not in captured.err


def test_the_saved_log_file_never_holds_a_registered_password(tmp_path) -> None:
    register_secret(SENTINEL)
    bus = LogBus()
    logger = logging.getLogger("opcua_workbench.test.saved")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.addHandler(bus)
    try:
        logger.warning("connecting with %s", SENTINEL)
        logger.warning("opened %s", "opc.tcp://127.0.0.1:4840")
    finally:
        logger.removeHandler(bus)
    target = tmp_path / "session.log"
    write_log_file(str(target), bus.snapshot())
    text = target.read_text(encoding="utf-8")
    assert "connecting with" in text and "opened opc.tcp://127.0.0.1:4840" in text
    assert SENTINEL not in text
