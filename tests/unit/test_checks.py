"""Check vocabulary and the versioned JSON/HTML reports."""

from __future__ import annotations

import json

from opcua_workbench.models import FAILED, PASSED, SKIPPED, CheckResult, CheckRun
from opcua_workbench.reporting import (
    REPORT_FORMAT,
    REPORT_VERSION,
    report_document,
    report_html,
    report_json,
)


def _run() -> CheckRun:
    return CheckRun(
        endpoint_url="opc.tcp://127.0.0.1:4840",
        results=(
            CheckResult("env.connection", "Session is connected", PASSED, "Connected", 1),
            CheckResult("env.server_status", "ServerStatus.State is readable", FAILED, "BadNodeIdUnknown", 2),
            CheckResult("protocol.read_value", "A variable value is readable", SKIPPED, "No demo namespace", 0),
        ),
    )


def test_the_summary_counts_every_status() -> None:
    run = _run()
    assert (run.passed(), run.failed(), run.skipped()) == (1, 1, 1)
    assert not run.ok()
    assert "1 passed, 1 failed, 1 skipped" in run.summary()


def test_a_run_without_a_failure_is_ok_only_if_something_passed() -> None:
    assert CheckRun(endpoint_url="", results=(CheckResult("a", "b", SKIPPED, "no session"),)).ok() is False
    assert CheckRun(endpoint_url="", results=(CheckResult("a", "b", PASSED, "fine"),)).ok() is True


def test_the_document_carries_the_format_and_the_version() -> None:
    document = report_document(_run())
    assert document["format"] == REPORT_FORMAT
    assert document["version"] == REPORT_VERSION
    assert document["summary"] == {"passed": 1, "failed": 1, "skipped": 1, "ok": False}
    assert [check["id"] for check in document["checks"]] == [
        "env.connection",
        "env.server_status",
        "protocol.read_value",
    ]


def test_the_json_report_is_parseable_and_keeps_the_status() -> None:
    text = report_json(_run())
    parsed = json.loads(text)
    assert parsed["checks"][1]["status"] == FAILED
    assert parsed["checks"][1]["detail"] == "BadNodeIdUnknown"
    assert text.endswith("\n")


def test_the_html_report_escapes_every_value() -> None:
    run = CheckRun(
        endpoint_url="opc.tcp://<script>alert(1)</script>",
        results=(
            CheckResult("protocol.read_value", "Value", FAILED, "<b>refused</b> & 'quoted'", 3),
        ),
    )
    text = report_html(run)
    assert "<script>" not in text
    assert "&lt;script&gt;" in text
    assert "&lt;b&gt;refused&lt;/b&gt; &amp; &#x27;quoted&#x27;" in text
    assert "protocol.read_value" in text
    assert f"{REPORT_FORMAT} {REPORT_VERSION}" in text
