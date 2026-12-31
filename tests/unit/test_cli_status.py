"""``opcua-wb-status`` output: a fact the server does not state is named as such."""

from __future__ import annotations

from datetime import UTC, datetime

from opcua_workbench import cli_status
from opcua_workbench.models import BuildInfo, OperationLimit, ServerStatusSnapshot


def _snapshot() -> ServerStatusSnapshot:
    return ServerStatusSnapshot(
        endpoint_url="opc.tcp://demo:4840",
        state="Running",
        current_time=datetime(2026, 12, 31, 10, 0, tzinfo=UTC),
        service_level=255,
        build_info=BuildInfo(
            product_uri="urn:demo:server",
            manufacturer_name="Demo",
            software_version="1.0",
            build_number="7",
        ),
        namespace_count=3,
        operation_limits=[
            OperationLimit("MaxNodesPerRead", 1000),
            OperationLimit("MaxNodesPerWrite", None, "BadNotSupported"),
        ],
        unavailable={"auditing": "not stated by the server"},
        read_at=datetime(2026, 12, 31, 10, 0, tzinfo=UTC),
    )


def test_the_text_names_the_state_the_build_and_every_limit() -> None:
    lines = cli_status.status_lines(_snapshot())
    assert "Server Running" in lines[0]
    assert "  Endpoint: opc.tcp://demo:4840" in lines
    assert "  ManufacturerName: Demo" in lines
    assert "  SoftwareVersion: 1.0" in lines
    assert "  MaxNodesPerRead: 1000" in lines
    assert "  MaxNodesPerWrite: not stated (BadNotSupported)" in lines
    assert "  auditing: not stated (not stated by the server)" in lines
    assert "  Read at: 2026-12-31T10:00:00+00:00" in lines


def test_a_fact_the_server_did_not_state_is_never_rendered_as_zero() -> None:
    lines = cli_status.status_lines(_snapshot())
    assert "  Auditing: " not in lines
    assert not any(line.endswith("MaxNodesPerWrite: 0") for line in lines)
