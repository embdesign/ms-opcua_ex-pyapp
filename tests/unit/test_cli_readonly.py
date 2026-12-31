"""The read-only headless twins: check reports, condition states, history windows."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from opcua_workbench import cli, cli_check, cli_conditions, cli_history
from opcua_workbench.models import (
    CheckResult,
    CheckRun,
    ConditionState,
    HistoryQuery,
    HistoryResult,
    HistorySample,
)

ENDPOINT = "opc.tcp://127.0.0.1:4840"


# -- opcua-wb-check ---------------------------------------------------------


def _run() -> CheckRun:
    return CheckRun(
        endpoint_url=ENDPOINT,
        results=(
            CheckResult("env.connection", "Session is connected", "passed", "connected", 0),
            CheckResult("protocol.read_value", "A variable value is readable", "failed", "Bad", 3),
        ),
        started_at=datetime(2026, 12, 31, 10, 0, tzinfo=UTC),
    )


def test_a_check_line_names_the_id_the_status_and_the_evidence() -> None:
    run = _run()
    lines = cli_check.report_text(run).splitlines()
    assert lines[0] == "PASSED  env.connection — Session is connected: connected"
    assert lines[1] == "FAILED  protocol.read_value — A variable value is readable: Bad (3 ms)"
    assert lines[2].startswith("1 passed, 1 failed, 0 skipped")
    assert run.ok() is False


def test_the_report_suffix_chooses_json_or_html_and_refuses_anything_else(tmp_path) -> None:
    run = _run()
    json_path = tmp_path / "check.json"
    html_path = tmp_path / "check.html"
    cli_check.write_report(json_path, run)
    cli_check.write_report(html_path, run)
    document = json.loads(json_path.read_text(encoding="utf-8"))
    assert document["format"] == "opcua-workbench-check-report"
    assert document["summary"]["failed"] == 1
    assert "<html" in html_path.read_text(encoding="utf-8").lower()

    with pytest.raises(cli.CliError) as refused:
        cli_check.write_report(tmp_path / "check.txt", run)
    assert "check.txt" in str(refused.value)
    assert ".json" in str(refused.value) and ".html" in str(refused.value)


def test_the_parser_defaults_to_stdout_and_accepts_a_report(tmp_path) -> None:
    parser = cli_check.build_parser()
    args = parser.parse_args(["--endpoint", ENDPOINT])
    assert args.output is None and args.json is False
    named = parser.parse_args(["--endpoint", ENDPOINT, "--output", str(tmp_path / "c.html")])
    assert named.output.endswith("c.html")


# -- opcua-wb-conditions ----------------------------------------------------


def test_a_condition_document_keeps_not_exposed_as_null() -> None:
    state = ConditionState(
        node_id="ns=2;s=DemoAlarm", browse_name="DemoAlarm", acked=False, enabled=True
    )
    document = cli_conditions.state_document(state)
    assert document["acked"] is False
    assert document["confirmed"] is None
    assert document["enabled"] is True
    assert document["retain"] is None
    assert document["exposes_any_state"] is True
    assert "ConfirmedState: not exposed" in document["line"]


def test_a_node_without_any_condition_component_says_so() -> None:
    state = ConditionState(node_id="ns=2;s=Line1", problems=("AckedState is not exposed by this node.",))
    lines = cli_conditions.state_lines(state)
    assert "no standard condition component was exposed by this node" in "\n".join(lines)
    assert any(line.startswith("  problem: AckedState") for line in lines)
    assert state.exposes_any_state() is False


def test_the_conditions_parser_needs_a_node() -> None:
    with pytest.raises(SystemExit):
        cli_conditions.build_parser().parse_args(["--endpoint", ENDPOINT])
    args = cli_conditions.build_parser().parse_args(
        ["--endpoint", ENDPOINT, "--node", "ns=2;s=A", "--node", "ns=2;s=B"]
    )
    assert args.node == ["ns=2;s=A", "ns=2;s=B"]


# -- opcua-wb-history -------------------------------------------------------


def test_an_iso_time_parses_with_or_without_a_zone_and_a_bad_one_is_refused() -> None:
    assert cli_history.parse_time("2026-12-31T10:00:00Z", "--start") == datetime(
        2026, 12, 31, 10, 0, tzinfo=UTC
    )
    assert cli_history.parse_time("2026-12-31T10:00:00", "--start").tzinfo is not None
    assert cli_history.parse_time(None, "--start") is None
    with pytest.raises(cli.CliError) as refused:
        cli_history.parse_time("yesterday", "--start")
    assert "--start" in str(refused.value)


def test_the_query_defaults_to_the_last_hour_and_keeps_explicit_bounds() -> None:
    parser = cli_history.build_parser()
    default = cli_history.query_from_args(
        parser.parse_args(["--endpoint", ENDPOINT, "--node", "ns=2;s=H"])
    )
    assert default.start is not None and default.end is not None
    assert default.end - default.start == timedelta(hours=1)

    explicit = cli_history.query_from_args(
        parser.parse_args(
            [
                "--endpoint",
                ENDPOINT,
                "--node",
                "ns=2;s=H",
                "--start",
                "2026-01-01T00:00:00Z",
                "--num-values",
                "5",
            ]
        )
    )
    assert explicit.start == datetime(2026, 1, 1, tzinfo=UTC)
    assert explicit.end is None
    assert explicit.num_values == 5


def test_the_history_document_names_the_window_and_every_value() -> None:
    result = HistoryResult(
        node_id="ns=2;s=HistoryValue",
        status="Good",
        samples=(
            HistorySample("1.0", "Good", datetime(2026, 12, 31, 9, 0, tzinfo=UTC)),
            HistorySample("2.0", "BadSensorFailure"),
        ),
        continuation=True,
        problems=("The server returned a continuation point",),
    )
    query = HistoryQuery(start=datetime(2026, 12, 31, 8, 0, tzinfo=UTC))
    document = cli_history.result_document(result, query)
    assert document["node_id"] == "ns=2;s=HistoryValue"
    assert document["count"] == 2
    assert document["good_count"] == 1
    assert document["continuation"] is True
    assert document["samples"][0]["source_timestamp"] == "2026-12-31T09:00:00+00:00"
    assert document["samples"][1]["status"] == "BadSensorFailure"
    assert "more values" in document["summary"]

    lines = cli_history.result_lines(result, query)
    assert lines[0].startswith("ns=2;s=HistoryValue: 2 value(s) read (Good)")
    assert any("no upper bound" in line for line in lines)
    assert any("BadSensorFailure" in line for line in lines)
    assert any(line.startswith("  problem: The server returned a continuation point") for line in lines)
