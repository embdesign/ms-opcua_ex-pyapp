"""Unit tests for the ``opcua-wb-events`` argument rules and line formatting (no server).

The headless twin of the Events tab must refuse an incomplete history request
*before* it connects, so these tests are about those rules and the text the
command prints. The guarded condition calls arrive with Phase 5.
"""

from __future__ import annotations

import pytest

from opcua_workbench import cli_events
from opcua_workbench.cli import CliError
from opcua_workbench.models import EventNotification
from opcua_workbench.opcua.event_service import SERVER_OBJECT_NODE_ID


def test_parser_defaults_target_the_server_object_and_run_for_ten_seconds() -> None:
    args = cli_events.build_parser().parse_args(["--endpoint", "opc.tcp://x:4840"])

    # The source is chosen in _run so that --help shows the real default.
    assert args.source is None
    assert SERVER_OBJECT_NODE_ID == "i=2253"
    assert args.event_type == ""
    assert args.seconds == 10.0
    assert args.count == 0
    assert args.refresh is False
    assert args.select is None


def _history_args(*extra: str):
    return cli_events.build_parser().parse_args(["--endpoint", "opc.tcp://x:4840", *extra])


def test_history_mode_is_exclusive_and_targets_one_source() -> None:
    cli_events._check_history_mode(_history_args("--history"))
    with pytest.raises(CliError, match="cannot also refresh"):
        cli_events._check_history_mode(_history_args("--history", "--refresh"))
    with pytest.raises(CliError, match="use --max-events"):
        cli_events._check_history_mode(_history_args("--history", "--count", "5"))
    with pytest.raises(CliError, match="one source"):
        cli_events._check_history_mode(_history_args("--history", "--source", "i=1", "--source", "i=2"))


def test_history_range_options_only_apply_to_a_history_read() -> None:
    with pytest.raises(CliError, match="only apply together with --history"):
        cli_events._check_history_mode(_history_args("--from", "2026-11-21T00:00:00Z"))
    with pytest.raises(CliError, match="must not be after"):
        cli_events._check_history_mode(
            _history_args(
                "--history",
                "--from",
                "2026-11-21T12:00:00Z",
                "--to",
                "2026-11-21T10:00:00Z",
            )
        )


def test_event_line_names_time_severity_type_source_and_message() -> None:
    notification = EventNotification(
        sequence=1,
        event_type="RefreshStartEventType",
        event_type_id="i=2787",
        source_node="i=2253",
        source_name="Server",
        severity=1,
        message="Pump stopped",
        time="2026-11-21T10:00:00.000Z",
    )

    line = cli_events._event_line(notification)

    assert "2026-11-21T10:00:00.000Z" in line
    assert "RefreshStartEventType" in line
    assert "Server" in line
    assert "Pump stopped" in line


def test_event_line_falls_back_to_the_received_time_and_source_node() -> None:
    notification = EventNotification(sequence=1, source_node="ns=2;s=Condition")

    line = cli_events._event_line(notification)

    assert "ns=2;s=Condition" in line
    assert notification.received_at.isoformat()[:10] in line
