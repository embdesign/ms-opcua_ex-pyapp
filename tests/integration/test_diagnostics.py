"""Server diagnostics against the demo server."""

from __future__ import annotations

import json
from pathlib import Path

from opcua_workbench.config import ConnectionSettings
from opcua_workbench.exporters import write_server_status


async def test_server_status_is_read_with_its_statuses(service, demo_model) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    snapshot = await service.read_server_status()

    assert snapshot.endpoint_url == demo_model.endpoint
    assert snapshot.state == "Running"
    assert snapshot.state_status == "Good"
    assert snapshot.current_time is not None
    assert snapshot.start_time is not None
    assert snapshot.start_time <= snapshot.current_time
    assert snapshot.service_level == 255
    assert snapshot.namespace_count >= 2
    assert snapshot.build_info.label()

    assert len(snapshot.operation_limits) == 7
    for limit in snapshot.operation_limits:
        if limit.value is None:
            assert limit.status != "Good", (limit.name, limit.status)
        else:
            assert limit.status == "Good"

    # The demo answers Good with a Null value for Auditing: that is "not stated",
    # never False.
    assert snapshot.auditing is None
    assert snapshot.unavailable.get("auditing") == "not stated by the server"


async def test_status_snapshot_export_round_trips(tmp_path, service, demo_model) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    snapshot = await service.read_server_status()
    path = write_server_status(tmp_path / "status.json", snapshot)
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    assert payload["format"] == "opcua-workbench-server-status"
    assert payload["status"]["state"] == "Running"
    assert payload["status"]["service_level"] == 255
    assert len(payload["status"]["operation_limits"]) == 7
