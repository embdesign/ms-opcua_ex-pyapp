"""The headless commands end to end against the demo server."""

from __future__ import annotations

import asyncio
import json

from opcua_workbench import cli, cli_compare, cli_export, cli_read, cli_status
from opcua_workbench.demo.demo_server import DEMO_PASSWORD, DEMO_USERNAME
from opcua_workbench.exporters import STATUS_FORMAT, load_snapshot_file


def _argv(tmp_path, demo_model, *extra: str) -> list[str]:
    return [
        "--endpoint",
        demo_model.endpoint,
        "--trust-store",
        str(tmp_path / "trust.json"),
        "--quiet",
        *extra,
    ]


async def test_read_prints_a_node_with_its_value_and_status(demo_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(
        cli_read.main, _argv(tmp_path, demo_model, "--node", "ns=2;s=Temperature")
    )
    assert code == cli.EXIT_OK
    output = capsys.readouterr().out
    assert "ns=2;s=Temperature (Variable)" in output
    assert "Value: 21.5 [Good]" in output
    assert "DataType: i=11" in output


async def test_read_json_reports_a_refused_node_and_exits_one(
    demo_model, tmp_path, capsys
) -> None:
    code = await asyncio.to_thread(
        cli_read.main, _argv(tmp_path, demo_model, "--node", "ns=2;s=Temperature", "--json")
    )
    assert code == cli.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["format"] == cli.SUMMARY_FORMAT
    assert payload["command"] == "read"
    assert payload["reads"][0]["value"] == "21.5"
    assert payload["reads"][0]["status"] == "Good"

    refused = await asyncio.to_thread(
        cli_read.main, _argv(tmp_path, demo_model, "--node", "ns=2;s=DoesNotExist")
    )
    assert refused == cli.EXIT_FAILED
    assert "BadNodeIdUnknown" in capsys.readouterr().out


async def test_status_prints_the_summary_and_writes_the_document(
    demo_model, tmp_path, capsys
) -> None:
    document = tmp_path / "status.json"
    code = await asyncio.to_thread(
        cli_status.main, _argv(tmp_path, demo_model, "--output", str(document))
    )
    assert code == cli.EXIT_OK
    output = capsys.readouterr().out
    assert "Server Running" in output
    assert "MaxNodesPerRead" in output
    loaded = json.loads(document.read_text(encoding="utf-8"))
    assert loaded["format"] == STATUS_FORMAT

    as_json = await asyncio.to_thread(cli_status.main, _argv(tmp_path, demo_model, "--json"))
    assert as_json == cli.EXIT_OK
    printed = json.loads(capsys.readouterr().out)
    assert printed["format"] == STATUS_FORMAT


async def test_export_writes_the_document_the_suffix_names(demo_model, tmp_path, capsys) -> None:
    snapshot = tmp_path / "space.json"
    code = await asyncio.to_thread(
        cli_export.main,
        _argv(tmp_path, demo_model, "--output", str(snapshot), "--max-nodes", "40", "--json"),
    )
    assert code == cli.EXIT_OK
    summary = json.loads(capsys.readouterr().out)
    assert summary["command"] == "export"
    assert summary["output"] == str(snapshot)
    assert summary["nodes"] >= 1
    loaded = load_snapshot_file(snapshot)
    assert loaded.node_count == summary["nodes"]

    csv_path = tmp_path / "space.csv"
    assert (
        await asyncio.to_thread(
            cli_export.main,
            _argv(tmp_path, demo_model, "--output", str(csv_path), "--max-nodes", "40"),
        )
        == cli.EXIT_OK
    )
    header = csv_path.read_text(encoding="utf-8").splitlines()[0].lstrip("\ufeff")
    assert header.startswith("node_id")

    nodeset = tmp_path / "space.xml"
    assert (
        await asyncio.to_thread(
            cli_export.main,
            _argv(tmp_path, demo_model, "--output", str(nodeset), "--max-nodes", "40"),
        )
        == cli.EXIT_OK
    )
    assert nodeset.exists()
    assert "<UANodeSet" in nodeset.read_text(encoding="utf-8")


async def test_an_export_that_reaches_its_budget_says_so(demo_model, tmp_path, capsys) -> None:
    snapshot = tmp_path / "small.json"
    code = await asyncio.to_thread(
        cli_export.main,
        _argv(
            tmp_path, demo_model, "--output", str(snapshot), "--max-nodes", "3", "--json"
        ),
    )
    assert code == cli.EXIT_OK
    summary = json.loads(capsys.readouterr().out)
    assert summary["nodes"] <= 3
    assert summary["complete"] is False
    assert summary["limits_hit"] is True


async def test_two_exports_of_the_same_server_compare_clean(
    demo_model, tmp_path, capsys
) -> None:
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    for path in (first, second):
        assert (
            await asyncio.to_thread(
                cli_export.main,
                _argv(tmp_path, demo_model, "--output", str(path), "--max-nodes", "40", "--values"),
            )
            == cli.EXIT_OK
        )
    capsys.readouterr()
    report = tmp_path / "report.json"
    code = await asyncio.to_thread(
        cli_compare.main,
        [
            "--reference",
            str(first),
            "--candidate",
            str(second),
            "--output",
            str(report),
        ],
    )
    assert code == cli.EXIT_OK
    output = capsys.readouterr().out
    assert "0 changed" in output
    assert report.exists()


async def test_a_password_comes_from_the_environment_only(
    demo_model, tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.delenv("TEST_WB_ABSENT", raising=False)
    missing = await asyncio.to_thread(
        cli_read.main,
        [
            "--endpoint",
            demo_model.endpoint,
            "--trust-store",
            str(tmp_path / "trust.json"),
            "--user",
            DEMO_USERNAME,
            "--password-env",
            "TEST_WB_ABSENT",
            "--node",
            "ns=2;s=Temperature",
        ],
    )
    assert missing == cli.EXIT_USAGE
    assert "TEST_WB_ABSENT" in capsys.readouterr().err

    monkeypatch.setenv("TEST_WB_PASSWORD", DEMO_PASSWORD)
    assert (
        await asyncio.to_thread(
            cli_read.main,
            [
                "--endpoint",
                demo_model.endpoint,
                "--trust-store",
                str(tmp_path / "trust.json"),
                "--user",
                DEMO_USERNAME,
                "--password-env",
                "TEST_WB_PASSWORD",
                "--node",
                "ns=2;s=Temperature",
                "--quiet",
            ],
        )
        == cli.EXIT_OK
    )
    assert "21.5" in capsys.readouterr().out


async def test_a_refusal_before_connecting_names_the_problem(
    demo_model, tmp_path, capsys
) -> None:
    bad_suffix = await asyncio.to_thread(
        cli_export.main,
        _argv(tmp_path, demo_model, "--output", str(tmp_path / "space.txt")),
    )
    assert bad_suffix == cli.EXIT_USAGE
    assert "space.txt" in capsys.readouterr().err

    bad_policy = await asyncio.to_thread(
        cli_read.main,
        _argv(tmp_path, demo_model, "--policy", "NoSuchPolicy", "--node", "i=85"),
    )
    assert bad_policy == cli.EXIT_USAGE
    assert "Known policies" in capsys.readouterr().err

    bad_endpoint = await asyncio.to_thread(
        cli_read.main,
        [
            "--endpoint",
            "opc.tcp://127.0.0.1:1",
            "--trust-store",
            str(tmp_path / "trust.json"),
            "--node",
            "i=85",
        ],
    )
    assert bad_endpoint == cli.EXIT_FAILED
    assert "error:" in capsys.readouterr().err
