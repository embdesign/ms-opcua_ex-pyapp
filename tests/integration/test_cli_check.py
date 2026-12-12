"""Headless ``opcua-wb-check`` end to end against the demo server."""

from __future__ import annotations

import asyncio
import json

from opcua_workbench import cli_check


def _argv(endpoint, tmp_path, *extra: str) -> list[str]:
    return ["--endpoint", endpoint, "--trust-store", str(tmp_path / "trust.json"), "--quiet", *extra]


async def test_cli_check_runs_the_read_only_suite(demo_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(
        cli_check.main,
        _argv(demo_model.endpoint, tmp_path, "--variable", demo_model.node_ids["temperature"]),
    )

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "Functional and interoperability checks" in captured.out
    assert "0 failed" in captured.out
    # The read-only suite never writes and skips the disruptive check.
    assert "connection_recovery" in captured.out
    assert "skip" in captured.out


async def test_cli_check_writes_the_tests_tab_report(demo_model, tmp_path, capsys) -> None:
    report = tmp_path / "checks.json"
    code = await asyncio.to_thread(
        cli_check.main,
        _argv(demo_model.endpoint, tmp_path, "--variable", demo_model.node_ids["temperature"], "--report", str(report)),
    )

    assert code == 0, capsys.readouterr().err
    document = json.loads(report.read_text(encoding="utf-8"))
    # The same canonical document the Tests tab writes, with the disclaimer.
    assert document["format"] == "opcua-functional-test-report"
    assert document["disclaimer"]
    assert document["summary"]["failed"] == 0


async def test_cli_check_json_output_is_the_run_document(demo_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(
        cli_check.main,
        _argv(demo_model.endpoint, tmp_path, "--variable", demo_model.node_ids["temperature"], "--json"),
    )

    captured = capsys.readouterr()
    assert code == 0, captured.err
    document = json.loads(captured.out)
    ids = [entry["id"] for entry in document["results"]]
    assert "variable_read" in ids
    assert all(entry["status"] != "failed" for entry in document["results"]), document["results"]

