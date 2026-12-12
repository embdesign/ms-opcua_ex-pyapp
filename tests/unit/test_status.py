"""Server-status snapshots and their document."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from opcua_workbench.errors import ExportError
from opcua_workbench.exporters import STATUS_FORMAT, status_document, write_server_status
from opcua_workbench.models import BuildInfo, OperationLimit, ServerStatusSnapshot


def _snapshot() -> ServerStatusSnapshot:
    started = datetime(2026, 12, 12, 6, 0, tzinfo=UTC)
    return ServerStatusSnapshot(
        endpoint_url="opc.tcp://demo:4840",
        state="Running",
        current_time=started + timedelta(hours=1),
        start_time=started,
        service_level=255,
        auditing=None,
        seconds_till_shutdown=None,
        shutdown_reason="",
        build_info=BuildInfo(
            product_uri="urn:demo:server",
            manufacturer_name="Demo",
            software_version="1.0",
            build_number="42",
        ),
        namespace_count=3,
        server_array_count=1,
        operation_limits=[
            OperationLimit("MaxNodesPerRead", 1000),
            OperationLimit("MaxNodesPerWrite", None, "not stated by the server"),
        ],
        unavailable={"auditing": "not stated by the server"},
    )


def test_document_is_versioned_and_names_the_unstated_facts() -> None:
    payload = status_document(_snapshot())
    assert payload["format"] == STATUS_FORMAT
    assert payload["format_version"] == 1
    assert payload["source"]["endpoint_url"] == "opc.tcp://demo:4840"
    status = payload["status"]
    assert status["state"] == "Running"
    assert status["service_level"] == 255
    assert status["auditing"] is None
    assert status["build_info"]["software_version"] == "1.0"
    assert status["operation_limits"][0] == {"name": "MaxNodesPerRead", "value": 1000, "status": "Good"}
    assert status["unavailable"] == {"auditing": "not stated by the server"}


def test_summary_states_what_was_not_reported() -> None:
    text = _snapshot().summary_text()
    assert "Server Running" in text
    assert "service level 255" in text
    assert "1 of 2 operation limit(s) stated" in text
    assert "1 fact(s) not stated" in text


def test_write_json_and_refuse_other_suffixes(tmp_path) -> None:
    target = tmp_path / "status.json"
    written = write_server_status(target, _snapshot())
    assert written == str(target)
    assert '"format": "opcua-workbench-server-status"' in target.read_text(encoding="utf-8")
    with pytest.raises(ExportError, match=".json"):
        write_server_status(tmp_path / "status.csv", _snapshot())


def test_operation_limit_text_is_explicit() -> None:
    assert OperationLimit("X", 5).text() == "5"
    assert OperationLimit("X", None).text() == "not stated"
