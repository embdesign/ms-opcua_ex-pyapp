"""Headless ``opcua-wb-status`` against the demo server.

The read-only ServerStatus snapshot is the Phase 2 surface; ``opcua-wb-nodes``
(node management) and ``opcua-wb-directory`` (FindServers) arrive with their
phases and their tests with them.
"""

from __future__ import annotations

import asyncio
import json

from opcua_workbench import cli_status


def _argv(endpoint, tmp_path, *extra: str) -> list[str]:
    return ["--endpoint", endpoint, "--trust-store", str(tmp_path / "trust.json"), "--quiet", *extra]


async def test_cli_status_reads_the_snapshot(demo_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(cli_status.main, _argv(demo_model.endpoint, tmp_path, "--json"))

    captured = capsys.readouterr()
    assert code == 0, captured.err
    document = json.loads(captured.out)
    assert document["format"] == "opcua-wb-status"
    assert document["status"]["state"] == "Running"
    # The capability limits the client depends on are part of the answer.
    assert document["status"]["limits"]


async def test_cli_status_limits_only_is_a_short_answer(demo_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(cli_status.main, _argv(demo_model.endpoint, tmp_path, "--limits-only"))

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "Capability limits" in captured.out
    assert "State" not in captured.out.split("\n")[0]
