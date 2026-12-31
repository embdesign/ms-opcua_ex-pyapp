"""The read-only headless twins end to end against the demo server."""

from __future__ import annotations

import asyncio
import json

from opcua_workbench import cli, cli_check, cli_conditions, cli_events, cli_history, cli_monitor


def _argv(demo_model, tmp_path, *extra: str) -> list[str]:
    return [
        "--endpoint",
        demo_model.endpoint,
        "--trust-store",
        str(tmp_path / "trust.json"),
        *extra,
    ]


async def test_check_prints_every_check_and_writes_the_report(
    demo_model, tmp_path, capsys
) -> None:
    report = tmp_path / "check.json"
    code = await asyncio.to_thread(cli_check.main, _argv(demo_model, tmp_path, "--output", str(report)))
    assert code == cli.EXIT_OK
    output = capsys.readouterr().out
    assert "PASSED  env.connection" in output
    assert "6 passed, 0 failed, 0 skipped" in output
    document = json.loads(report.read_text(encoding="utf-8"))
    assert document["format"] == "opcua-workbench-check-report"
    assert document["summary"]["passed"] == 6
    assert document["summary"]["ok"] is True

    as_json = await asyncio.to_thread(cli_check.main, _argv(demo_model, tmp_path, "--json"))
    assert as_json == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["summary"]["passed"] == 6

    html_report = tmp_path / "check.html"
    assert (
        await asyncio.to_thread(
            cli_check.main, _argv(demo_model, tmp_path, "--output", str(html_report))
        )
        == cli.EXIT_OK
    )
    assert "<html" in html_report.read_text(encoding="utf-8").lower()

    bad_suffix = await asyncio.to_thread(
        cli_check.main, _argv(demo_model, tmp_path, "--output", str(tmp_path / "check.txt"))
    )
    assert bad_suffix == cli.EXIT_USAGE
    assert "check.txt" in capsys.readouterr().err


async def test_conditions_read_the_demo_alarm_and_refuse_a_plain_object(
    demo_model, tmp_path, capsys
) -> None:
    alarm = await asyncio.to_thread(
        cli_conditions.main, _argv(demo_model, tmp_path, "--node", "ns=2;s=DemoAlarm")
    )
    assert alarm == cli.EXIT_OK, "a missing optional component is not a failure"
    output = capsys.readouterr().out
    assert "DemoAlarm — AckedState: false" in output
    assert "ConfirmedState: not exposed" in output
    assert "EnabledState: true" in output

    plain = await asyncio.to_thread(
        cli_conditions.main, _argv(demo_model, tmp_path, "--node", "ns=2;s=Line1")
    )
    assert plain == cli.EXIT_FAILED
    assert "no standard condition component was exposed" in capsys.readouterr().out

    as_json = await asyncio.to_thread(
        cli_conditions.main,
        _argv(demo_model, tmp_path, "--node", "ns=2;s=DemoAlarm", "--json"),
    )
    assert as_json == cli.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    state = payload["states"][0]
    assert state["acked"] is False
    assert state["confirmed"] is None, "not exposed is null, never false"
    assert state["enabled"] is True


async def test_history_reads_the_seeded_demo_series(demo_model, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(
        cli_history.main, _argv(demo_model, tmp_path, "--node", "ns=2;s=HistoryValue")
    )
    assert code == cli.EXIT_OK
    output = capsys.readouterr().out
    assert "3 value(s) read (Good)" in output
    assert "= 1.0 (Good)" in output
    assert "= 3.0 (Good)" in output

    as_json = await asyncio.to_thread(
        cli_history.main,
        _argv(
            demo_model,
            tmp_path,
            "--node",
            "ns=2;s=HistoryValue",
            "--start",
            "2020-01-01T00:00:00Z",
            "--json",
        ),
    )
    assert as_json == cli.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    result = payload["result"]
    assert result["count"] == 3
    assert result["status"] == "Good"
    assert "no upper bound" in result["window"]

    bad_time = await asyncio.to_thread(
        cli_history.main,
        _argv(demo_model, tmp_path, "--node", "ns=2;s=HistoryValue", "--start", "yesterday"),
    )
    assert bad_time == cli.EXIT_USAGE
    assert "--start" in capsys.readouterr().err


async def test_monitor_prints_a_live_sample_and_stops_on_the_count(
    updating_demo, tmp_path, capsys
) -> None:
    code = await asyncio.to_thread(
        cli_monitor.main,
        _argv(
            updating_demo,
            tmp_path,
            "--node",
            "ns=2;s=Temperature",
            "--count",
            "1",
            "--duration",
            "15",
        ),
    )
    assert code == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "ns=2;s=Temperature =" in captured.out
    assert "1 sample(s); stopped by count" in captured.err


async def test_monitor_json_prints_one_object_per_sample(
    updating_demo, tmp_path, capsys
) -> None:
    code = await asyncio.to_thread(
        cli_monitor.main,
        _argv(
            updating_demo,
            tmp_path,
            "--node",
            "ns=2;s=Temperature",
            "--count",
            "1",
            "--duration",
            "15",
            "--json",
        ),
    )
    assert code == cli.EXIT_OK
    first = capsys.readouterr().out.splitlines()[0]
    payload = json.loads(first)
    assert payload["node_id"] == "ns=2;s=Temperature"
    assert payload["status"] == "Good"
    assert payload["received_at"]


async def test_events_print_a_live_event_and_stop_on_the_count(
    updating_demo, tmp_path, capsys
) -> None:
    code = await asyncio.to_thread(
        cli_events.main,
        _argv(updating_demo, tmp_path, "--count", "1", "--duration", "15", "--json"),
    )
    assert code == cli.EXIT_OK
    captured = capsys.readouterr()
    payload = json.loads(captured.out.splitlines()[0])
    assert "Demo event" in payload["message"]
    assert payload["source_node"]
    assert "1 event(s) from i=2253; stopped by count" in captured.err


async def test_a_monitor_on_a_refused_node_exits_one(updating_demo, tmp_path, capsys) -> None:
    code = await asyncio.to_thread(
        cli_monitor.main,
        _argv(
            updating_demo,
            tmp_path,
            "--node",
            "ns=2;s=DoesNotExist",
            "--count",
            "1",
            "--duration",
            "5",
        ),
    )
    assert code == cli.EXIT_FAILED
    captured = capsys.readouterr()
    assert "refused:" in captured.err
