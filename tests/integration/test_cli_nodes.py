"""Headless ``opcua-wb-nodes`` end to end against the demo server.

The demo server runs without an Admin role, so a real create/delete is refused
with ``BadUserAccessDenied`` — which is exactly what these tests use: the
request must reach the server exactly once and be reported with its StatusCode,
never retried. The refusals (no ``--confirm``, no master enable) must never
connect at all.
"""

from __future__ import annotations

import asyncio
import json

from opcua_workbench import cli_nodes


def _argv(tmp_path, model, *extra: str) -> list[str]:
    return [
        "--endpoint",
        model.endpoint,
        "--trust-store",
        str(tmp_path / "trust.json"),
        "--quiet",
        *extra,
    ]


async def test_an_unconfirmed_create_never_connects(demo_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(
        cli_nodes.main,
        _argv(tmp_path, demo_model, "--create", "Object", "--parent", demo_model.node_ids["plant"], "--name", "Extra"),
    )

    assert code == 2
    assert "--confirm" in capsys.readouterr().err


async def test_a_confirmed_create_needs_the_master_enable(demo_model, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_nodes, "_master_enabled", lambda: False)
    code = await asyncio.to_thread(
        cli_nodes.main,
        _argv(
            tmp_path,
            demo_model,
            "--create",
            "Object",
            "--parent",
            demo_model.node_ids["plant"],
            "--name",
            "Extra",
            "--confirm",
        ),
    )

    assert code == 2
    err = capsys.readouterr().err
    assert "Allow guarded operations" in err
    assert "guarded_operations_enabled" in err


async def test_a_confirmed_guarded_create_reaches_the_server_once(demo_model, tmp_path, monkeypatch, capsys) -> None:
    # The demo server has no Admin role: the request is sent exactly once and
    # refused with its StatusCode. That is device behaviour, reported honestly.
    monkeypatch.setattr(cli_nodes, "_master_enabled", lambda: True)
    code = await asyncio.to_thread(
        cli_nodes.main,
        _argv(
            tmp_path,
            demo_model,
            "--create",
            "Object",
            "--parent",
            demo_model.node_ids["plant"],
            "--name",
            "Extra",
            "--confirm",
            "--json",
        ),
    )

    assert code == 3  # sent and refused by the server
    document = json.loads(capsys.readouterr().out)
    assert document["format"] == "opcua-wb-nodes"
    assert document["action"] == "create"
    assert document["status"] == "failed"
    assert document["create"]["sent"] is True
    assert document["create"]["status_code"] == "BadUserAccessDenied"


async def test_a_confirmed_guarded_attribute_write_is_refused_by_the_server(
    demo_model, tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli_nodes, "_master_enabled", lambda: True)
    code = await asyncio.to_thread(
        cli_nodes.main,
        _argv(
            tmp_path,
            demo_model,
            "--node",
            demo_model.node_ids["temperature"],
            "--attribute",
            "Description",
            "--text",
            "set by the CLI test",
            "--confirm",
        ),
    )

    assert code == 3
    out = capsys.readouterr().out
    assert "Description" in out
    assert "BadUserAccessDenied" in out


async def test_a_bad_parent_node_id_is_refused_before_connecting(demo_model, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli_nodes, "_master_enabled", lambda: True)
    code = await asyncio.to_thread(
        cli_nodes.main,
        _argv(tmp_path, demo_model, "--create", "Object", "--parent", "not-a-node-id", "--name", "X", "--confirm"),
    )

    assert code == 2
    assert "not-a-node-id" in capsys.readouterr().err


def test_the_guarded_options_are_documented() -> None:
    text = cli_nodes.build_parser().format_help()
    for flag in ("--create", "--delete", "--attribute", "--confirm"):
        assert flag in text
    assert "Allow guarded operations" in text
