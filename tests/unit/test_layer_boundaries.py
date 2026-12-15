"""Architecture boundaries, proven in subprocesses and by source scanning."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src" / "opcua_workbench"

PURE_MODULES = (
    "opcua_workbench.models",
    "opcua_workbench.config",
    "opcua_workbench.defaults",
    "opcua_workbench.project",
    "opcua_workbench.layouts",
    "opcua_workbench.errors",
    "opcua_workbench.logging_setup",
    "opcua_workbench.operator_text",
    "opcua_workbench.reporting",
    "opcua_workbench.trend",
    "opcua_workbench.settings_registry",
    "opcua_workbench.exporters",
    "opcua_workbench.recording",
    "opcua_workbench.sequence_document",
)


def _run(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_pure_modules_import_neither_asyncua_nor_qt() -> None:
    for module in PURE_MODULES:
        code = (
            "import sys\n"
            f"import {module}\n"
            "bad = [name for name in ('asyncua', 'PySide6') if name in sys.modules]\n"
            "assert not bad, bad\n"
        )
        result = _run(code)
        assert result.returncode == 0, f"{module} pulled in {result.stderr or result.stdout}"


def test_only_the_client_factory_constructs_a_client() -> None:
    pattern = re.compile(r"\bClient\(")
    offenders = []
    for path in sorted((SRC / "opcua").glob("*.py")):
        if path.name == "client_factory.py":
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(path.name)
    assert offenders == []


def test_the_gui_does_not_import_asyncua() -> None:
    offenders = []
    for path in sorted((SRC / "gui").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if re.search(r"^\s*(from|import)\s+asyncua", text, re.MULTILINE):
            offenders.append(str(path.relative_to(SRC)))
    assert offenders == []


def test_only_the_async_runner_imports_asyncio_in_the_gui() -> None:
    offenders = []
    for path in sorted((SRC / "gui").rglob("*.py")):
        if path.name == "async_runner.py":
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(r"^\s*(from|import)\s+asyncio", text, re.MULTILINE):
            offenders.append(str(path.relative_to(SRC)))
    assert offenders == []


def test_only_monitor_session_creates_subscriptions() -> None:
    """One subscription path: a page must not build its own subscription."""
    pattern = re.compile(r"create_subscription\s*\(")
    offenders = []
    for path in sorted((SRC / "opcua").glob("*.py")):
        if path.name in {"monitor_session.py", "event_session.py"}:
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(path.name)
    assert offenders == []


def test_only_event_session_subscribes_to_events() -> None:
    pattern = re.compile(r"subscribe_events\s*\(")
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        if path.name == "event_session.py":
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path.relative_to(SRC)))
    assert offenders == []


def test_the_condition_reader_stays_read_only() -> None:
    """Condition state is read on demand: no write, no method call, no subscription."""
    text = (SRC / "opcua" / "condition_state.py").read_text(encoding="utf-8")
    for forbidden in ("write_value", "write_attribute", "call_method", "create_subscription", "subscribe_"):
        assert forbidden not in text, f"condition_state.py must not contain {forbidden!r}"


def test_only_write_service_builds_a_write_or_call_request() -> None:
    """One write path: nothing else may build a UA Write or Call request."""
    pattern = re.compile(
        r"WriteParameters\s*\(|NodesToWrite|CallMethodRequest\s*\(|attribute_service"
    )
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        if path.name == "write_service.py":
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path.relative_to(SRC)))
    assert offenders == []


def test_every_write_sender_requires_an_authority_without_a_default() -> None:
    """A write can never be sent without naming who asked for it."""
    text = (SRC / "opcua" / "write_service.py").read_text(encoding="utf-8")
    assert text.count("authorization: WriteAuthority") == 3, "all three senders take an authority"
    assert "authorization: WriteAuthority" in text
    assert "authorization: WriteAuthority | None" not in text
    assert "authorization: WriteAuthority =" not in text
    assert "WriteAuthority()" not in text, "an authority must always be named"


def test_the_sequence_runner_never_sends_a_request_of_its_own() -> None:
    """A sequence sends through the one write path, never with a request of its own."""
    text = (SRC / "opcua" / "sequence_runner.py").read_text(encoding="utf-8")
    for forbidden in ("WriteParameters", "CallMethodRequest", "WriteValue", "import asyncua"):
        assert forbidden not in text, f"sequence_runner.py must not contain {forbidden!r}"
    assert "authorization: WriteAuthority" in text


def test_only_node_management_builds_a_node_change_request() -> None:
    """One node-management path: nothing else may build an AddNodes or DeleteNodes request."""
    pattern = re.compile(
        r"AddNodesItem\s*\(|DeleteNodesItem\s*\(|NodesToAdd|NodesToDelete|\.add_nodes\s*\(|\.delete_nodes\s*\("
    )
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        if path.name == "node_management.py":
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path.relative_to(SRC)))
    assert offenders == []


def test_every_node_management_sender_requires_an_authority_without_a_default() -> None:
    """A node change can never be sent without naming who asked for it."""
    text = (SRC / "opcua" / "node_management.py").read_text(encoding="utf-8")
    assert text.count("authorization: WriteAuthority") == 2, "both senders take an authority"
    assert "authorization: WriteAuthority | None" not in text
    assert "authorization: WriteAuthority =" not in text
    assert "WriteAuthority()" not in text, "an authority must always be named"


def test_the_demo_server_is_the_only_other_writer() -> None:
    """The demo server writes its own model; it is not a client write path."""
    offenders = []
    for path in sorted((SRC / "demo").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "write_service" in text:
            offenders.append(str(path.relative_to(SRC)))
    assert offenders == []
