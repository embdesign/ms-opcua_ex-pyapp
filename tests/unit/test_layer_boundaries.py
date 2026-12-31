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
    "opcua_workbench.certificates",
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


def test_a_server_certificate_is_approved_in_one_place() -> None:
    """The dialog only asks; the Sessions page is the one GUI approval decision."""
    askers = [
        path.name
        for path in sorted((SRC / "gui").rglob("*.py"))
        if path.name != "certificate_dialog.py"
        and "ask_certificate_approval(" in path.read_text(encoding="utf-8")
    ]
    assert askers == ["sessions_page.py"]
    writers = [
        path.name
        for path in sorted((SRC / "gui").rglob("*.py"))
        if "trust_store.add(" in path.read_text(encoding="utf-8")
    ]
    assert writers == ["sessions_page.py"]
    certificate_gui = (
        SRC / "gui" / "certificate_dialog.py"
    ).read_text(encoding="utf-8")
    assert "certificate_approval_text" in certificate_gui
    assert "is_trusted" not in certificate_gui, "the dialog shows one certificate; it decides nothing"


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


def test_only_file_transfer_uses_the_file_type_open_modes() -> None:
    """One device-file path: only file_transfer.py (and the demo server) names OpenFileMode."""
    pattern = re.compile(r"OpenFileMode")
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        if path.name in {"file_transfer.py", "demo_server.py"}:
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path.relative_to(SRC)))
    assert offenders == []


def test_the_headless_commands_use_the_one_service_and_never_build_a_request() -> None:
    """Every ``cli*`` module calls WorkbenchService; none constructs a client or a request."""
    forbidden = (
        "Client(",
        "WriteParameters",
        "CallMethodRequest",
        "OpenFileMode",
        ".add_nodes(",
        ".delete_nodes(",
        "create_subscription",
        "subscribe_events",
    )
    offenders = []
    for path in sorted(SRC.glob("cli*.py")):
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            if needle in text:
                offenders.append(f"{path.name}: {needle}")
    assert offenders == []


def test_the_guard_is_decided_in_one_place() -> None:
    """Only ``cli.require_guard`` reads the master enable; a command invents no rule of its own."""
    for path in sorted(SRC.glob("cli*.py")):
        text = path.read_text(encoding="utf-8")
        if path.name != "cli.py":
            assert "guarded_operations_enabled" not in text, path.name
            assert "WriteAuthority(" not in text, f"{path.name} must use the guard's authority"
    for name in ("cli_write.py", "cli_nodes.py", "cli_file.py", "cli_sequence.py"):
        assert "cli.require_guard" in (SRC / name).read_text(encoding="utf-8"), name


def test_the_explicit_restore_reuses_the_one_write_sender() -> None:
    """A restore is the same single write, never a second request builder."""
    text = (SRC / "opcua" / "service.py").read_text(encoding="utf-8")
    assert "async def restore_node_value" in text
    snippet = text.split("async def restore_node_value", 1)[1].split("async def", 1)[0]
    assert "write_service.send_prepared_write" in snippet
    assert "WriteParameters" not in snippet
    assert "WriteValue" not in snippet


def test_every_file_transfer_sender_requires_an_authority_without_a_default() -> None:
    """A device-file write can never be sent without naming who asked for it."""
    text = (SRC / "opcua" / "file_transfer.py").read_text(encoding="utf-8")
    assert text.count("authorization: WriteAuthority") >= 1
    assert "authorization: WriteAuthority | None" not in text
    assert "authorization: WriteAuthority =" not in text
    assert "WriteAuthority()" not in text, "an authority must always be named"


def test_the_file_transfer_sends_only_through_the_one_write_path() -> None:
    """Every FileType method call is prepared and sent by write_service, never rebuilt."""
    text = (SRC / "opcua" / "file_transfer.py").read_text(encoding="utf-8")
    assert "write_service.prepare_call" in text
    assert "write_service.send_prepared_call" in text
    for forbidden in ("CallMethodRequest", "session.call(", "WriteParameters"):
        assert forbidden not in text, f"file_transfer.py must not contain {forbidden!r}"
