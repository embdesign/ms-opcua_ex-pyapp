"""The read-only checks against the demo server."""

from __future__ import annotations

import json

from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.models import PASSED, SKIPPED
from opcua_workbench.opcua import WorkbenchService
from opcua_workbench.reporting import REPORT_FORMAT, REPORT_VERSION, report_json


async def test_a_disconnected_service_skips_every_check() -> None:
    service = WorkbenchService(trust_store=TrustStore())
    try:
        run = await service.run_checks()
        assert run.passed() == 0
        assert run.failed() == 0
        assert run.skipped() == 6
        assert all(result.status == SKIPPED for result in run.results)
        assert run.endpoint_url == ""
    finally:
        await service.shutdown()


async def test_the_demo_server_passes_every_read_only_check(tmp_path, demo_model) -> None:
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    try:
        await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
        run = await service.run_checks()
        assert run.failed() == 0
        assert run.skipped() == 0
        assert run.passed() == 6
        assert run.ok()
        assert run.endpoint_url == demo_model.endpoint
        statuses = {result.check_id: result.status for result in run.results}
        assert statuses == {
            "env.connection": PASSED,
            "env.server_status": PASSED,
            "env.namespace_array": PASSED,
            "protocol.browse_objects": PASSED,
            "protocol.read_browse_name": PASSED,
            "protocol.read_value": PASSED,
        }
        assert any("Temperature" in result.detail for result in run.results if result.status == PASSED)

        document = json.loads(report_json(run))
        assert document["format"] == REPORT_FORMAT
        assert document["version"] == REPORT_VERSION
        assert document["summary"]["ok"] is True
    finally:
        await service.shutdown()


async def test_a_check_never_reports_a_pass_without_reading(tmp_path, demo_model) -> None:
    """After a disconnect the same run is skipped, not a stale pass."""
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    try:
        await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
        assert (await service.run_checks()).failed() == 0
        await service.disconnect()
        run = await service.run_checks()
        assert run.passed() == 0
        assert run.failed() == 0  # no failure was invented either
        assert run.skipped() == 6
    finally:
        await service.shutdown()
