"""Architecture guards: layer boundaries that must not regress.

The pure core (``models``, ``config``, ``defaults``, ``project``, ``formatting``,
``errors``, ``logging_setup``) must import neither asyncua nor Qt. Each module is
imported in its own subprocess, so the probe observes exactly what importing that
one module (and its dependencies) pulls in, and a regression names the offending
module.

The remaining rules enforce the documented single-owner invariants. Rules whose
owner module belongs to a later phase are phrased as "no site outside the owner"
so they hold vacuously today and start failing the moment a second implementation
appears; the owner module must exist before its positive assertion is added.
"""

from __future__ import annotations

import ast
import inspect
import subprocess
import sys
from pathlib import Path

import pytest

from opcua_workbench.opcua import file_transfer, history_service, node_management, write_service

#: Modules documented as importing neither asyncua nor Qt (AGENTS.md, docs/architecture.md).
_PURE_MODULES = (
    "opcua_workbench",
    "opcua_workbench.models",
    "opcua_workbench.config",
    "opcua_workbench.defaults",
    "opcua_workbench.project",
    "opcua_workbench.formatting",
    "opcua_workbench.errors",
    "opcua_workbench.logging_setup",
    "opcua_workbench.exporters",
    "opcua_workbench.recording",
    "opcua_workbench.compare",
    "opcua_workbench.reporting",
    "opcua_workbench.trend",
    "opcua_workbench.layouts",
    "opcua_workbench.settings_registry",
    "opcua_workbench.shortcuts",
    "opcua_workbench.sequence_document",
)

_PROBE = """
import importlib
import sys

importlib.import_module(sys.argv[1])
forbidden = ("asyncua", "PySide6", "PySide2", "shiboken6")
print(",".join(name for name in forbidden if name in sys.modules))
"""

#: Repository-relative package root, independent of the working directory.
_PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "opcua_workbench"

#: The only module that may construct an asyncua client.
_CLIENT_MODULE = "opcua/session_setup.py"
#: The only GUI module that may import asyncio.
_ASYNC_BRIDGE = "gui/async_runner.py"
#: The only module that may send a write or a method call (Phase 5).
_SEND_MODULE = "opcua/write_service.py"
#: The only module that may send AddNodes/DeleteNodes.
_STRUCTURE_MODULE = "opcua/node_management.py"
#: The only module that may send a HistoryUpdate.
_HISTORY_UPDATE_MODULE = "opcua/history_service.py"
#: The only module that may build a FileType open mode (a transfer is one sequence of calls).
_FILE_TRANSFER_MODULE = "opcua/file_transfer.py"
#: The demo server writes its own local model and is never a client.
_SEND_EXEMPT_PREFIXES = ("demo/",)
_SEND_ATTRIBUTES = ("write_value", "call_method")
_STRUCTURE_ATTRIBUTES = ("add_nodes", "delete_nodes")
_HISTORY_UPDATE_ATTRIBUTES = ("history_update",)
#: The Qt-free headless CLIs that exist today; the guarded CLIs join this list
#: with their modules (``tests/unit/test_cli_registration.py`` keeps them in step).
_CLI_FRONT_ENDS = (
    "cli.py",
    "cli_check.py",
    "cli_compare.py",
    "cli_conditions.py",
    "cli_events.py",
    "cli_file.py",
    "cli_history.py",
    "cli_monitor.py",
    "cli_nodes.py",
    "cli_read.py",
    "cli_sequence.py",
    "cli_status.py",
    "cli_write.py",
)
#: Calls the read-only condition-state reader must never make.
_MUTATING_ATTRIBUTES = (
    "write_value",
    "call_method",
    "history_update",
    "add_nodes",
    "delete_nodes",
    "condition_action",
    "refresh_conditions",
)


@pytest.mark.parametrize("module", _PURE_MODULES)
def test_pure_module_imports_neither_asyncua_nor_qt(module: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _PROBE, module],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"{module} could not be imported in isolation:\n{result.stderr}"
    assert result.stdout.strip() == "", f"{module} must stay Qt-free and asyncua-free: {result.stdout.strip()}"


def _call_sites(
    names: tuple[str, ...],
    *,
    attribute: bool = True,
    skip: tuple[str, ...] = (),
) -> dict[str, list[int]]:
    """Every call to one of ``names`` in the package, keyed by relative path."""
    sites: dict[str, list[int]] = {}
    for path in sorted(_PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(_PACKAGE_ROOT).as_posix()
        if relative in skip or relative.startswith(_SEND_EXEMPT_PREFIXES):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if attribute:
                if not isinstance(node.func, ast.Attribute) or node.func.attr not in names:
                    continue
            elif not isinstance(node.func, ast.Name) or node.func.id not in names:
                continue
            sites.setdefault(relative, []).append(node.lineno)
    return sites


def test_only_session_setup_constructs_an_asyncua_client() -> None:
    """No module outside the composition seam may build a client.

    Vacuously true until ``opcua/session_setup.py`` exists; the moment a
    ``Client(...)`` appears anywhere else this fails.
    """
    sites = _call_sites(("Client",), attribute=False, skip=(_CLIENT_MODULE,))
    assert sites == {}, f"construct the asyncua client only in {_CLIENT_MODULE}: {sites}"


def test_only_async_runner_imports_asyncio_in_the_gui() -> None:
    """The GUI thread must never touch asyncio directly."""
    gui_root = _PACKAGE_ROOT / "gui"
    sites: dict[str, list[int]] = {}
    if gui_root.is_dir():
        for path in sorted(gui_root.rglob("*.py")):
            relative = path.relative_to(_PACKAGE_ROOT).as_posix()
            if relative == _ASYNC_BRIDGE:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                if any(name == "asyncio" or name.startswith("asyncio.") for name in names):
                    sites.setdefault(relative, []).append(node.lineno)
    assert sites == {}, f"only {_ASYNC_BRIDGE} may bridge asyncio into the GUI: {sites}"


def test_the_gui_never_constructs_a_service_itself() -> None:
    """One composition root: every session's service comes from ``session.py``.

    The window shell and the pages receive a service; they never build one. A
    second construction site would silently fork the trust store, the namespace
    table and the client, so the GUI tree is scanned for ``OpcUaService(...)``
    calls (annotations and imports are fine).
    """
    gui_root = _PACKAGE_ROOT / "gui"
    sites: dict[str, list[int]] = {}
    if gui_root.is_dir():
        for path in sorted(gui_root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "OpcUaService":
                    relative = path.relative_to(_PACKAGE_ROOT).as_posix()
                    sites.setdefault(relative, []).append(node.lineno)
    assert sites == {}, f"build a session only in session.py (open_session_context): {sites}"


def test_only_write_service_sends_writes_and_calls() -> None:
    """There is exactly one write/method-call implementation (owner lands in Phase 5)."""
    sites = _call_sites(_SEND_ATTRIBUTES, skip=(_SEND_MODULE,))
    # ``write_service.call_method(...)`` is the one path, not a second implementation.
    filtered: dict[str, list[int]] = {}
    for relative, lines in sites.items():
        tree = ast.parse((_PACKAGE_ROOT / relative).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _SEND_ATTRIBUTES
                and node.lineno in lines
                and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "write_service")
            ):
                filtered.setdefault(relative, []).append(node.lineno)
    assert filtered == {}, f"send a write/call through {_SEND_MODULE} instead: {filtered}"


def test_only_node_management_sends_add_or_delete_nodes() -> None:
    """There is exactly one AddNodes/DeleteNodes implementation."""
    sites = _call_sites(_STRUCTURE_ATTRIBUTES, skip=(_STRUCTURE_MODULE,))
    assert sites == {}, f"send AddNodes/DeleteNodes through {_STRUCTURE_MODULE} instead: {sites}"


def _attribute_call_sites(attributes: tuple[str, ...]) -> dict[str, list[int]]:
    """Every call to one of ``attributes`` as a method, keyed by relative path."""
    sites: dict[str, list[int]] = {}
    for path in sorted(_PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(_PACKAGE_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr in attributes:
                sites.setdefault(relative, []).append(node.lineno)
    return sites


def test_only_history_service_sends_a_history_update() -> None:
    """There is exactly one HistoryUpdate implementation."""
    sites = _attribute_call_sites(_HISTORY_UPDATE_ATTRIBUTES)
    assert set(sites) == {_HISTORY_UPDATE_MODULE}, (
        f"send a HistoryUpdate only through {_HISTORY_UPDATE_MODULE}: {sites}"
    )


def test_condition_state_reader_is_read_only() -> None:
    """The condition-state reader may only browse and read, never send."""
    sites = _attribute_call_sites(_MUTATING_ATTRIBUTES)
    assert "opcua/condition_state.py" not in sites, (
        "opcua/condition_state.py must only browse and read: "
        f"{sites.get('opcua/condition_state.py')}"
    )


def test_node_management_requires_an_authority() -> None:
    """The structural senders state their authority: keyword-only, no default."""
    for name in ("create_node", "delete_node"):
        parameter = inspect.signature(getattr(node_management, name)).parameters.get("authorization")
        assert parameter is not None, f"{name} must state the authority it sends under"
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, f"{name}: authorization must be keyword-only"
        assert parameter.default is inspect.Parameter.empty, f"{name}: authorization must not have a default"


def test_only_file_transfer_builds_file_open_modes() -> None:
    """A FileType transfer is one sequence of calls; only one module may build its open modes."""
    sites: dict[str, list[int]] = {}
    for path in sorted(_PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(_PACKAGE_ROOT).as_posix()
        if relative == _FILE_TRANSFER_MODULE or relative.startswith(_SEND_EXEMPT_PREFIXES):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "OpenFileMode":
                sites.setdefault(relative, []).append(node.lineno)
    assert sites == {}, f"build FileType open modes in {_FILE_TRANSFER_MODULE} instead: {sites}"


def test_file_transfer_sends_only_through_the_write_service() -> None:
    """Reuse the one send implementation: no method call assembled inside file_transfer."""
    tree = ast.parse((_PACKAGE_ROOT / _FILE_TRANSFER_MODULE).read_text(encoding="utf-8"))
    called = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "call_method" not in called
    assert {"prepare_call", "send_prepared_call"} <= called
    parameter = inspect.signature(file_transfer.upload_file).parameters.get("authorization")
    assert parameter is not None and parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is inspect.Parameter.empty


def test_write_service_stays_transport_neutral() -> None:
    """The one send implementation imports neither Qt, the GUI nor the defaults module."""
    tree = ast.parse((_PACKAGE_ROOT / _SEND_MODULE).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    segments = {part for name in imported for part in name.split(".") if part}
    forbidden = segments & {"gui", "defaults", "PySide6", "PySide2", "shiboken6"}
    assert forbidden == set(), f"write_service must stay Qt-free and default-free: {sorted(forbidden)}"


def test_cli_front_ends_do_not_import_asyncua() -> None:
    """The headless CLIs are adapters over the services, never a second protocol layer."""
    for front_end in _CLI_FRONT_ENDS:
        path = _PACKAGE_ROOT / front_end
        if not path.exists():
            continue  # a CLI that has not landed yet; test_cli_registration owns the list
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        assert not any(name == "asyncua" or name.startswith("asyncua.") for name in imported), (
            f"{front_end} must stay a Qt-free adapter over OpcUaService, not touch asyncua"
        )


#: Modules a file under recording/ may never import: recording is offline-only,
#: so it may neither talk to a device nor reach the GUI/asyncio machinery.
_RECORDING_FORBIDDEN_IMPORTS = ("asyncua", "asyncio", "PySide6", "PySide2", "shiboken6")


def test_recording_is_pure_offline_storage() -> None:
    """Every file under recording/ is stdlib-only storage: no device, no Qt, no asyncio.

    A recording is written from notification objects that were already delivered
    and read back offline; constructing a client or awaiting a coroutine anywhere
    under ``recording/`` would break the "replay never contacts a server" rule.
    """
    recording_root = _PACKAGE_ROOT / "recording"
    offenders: dict[str, list[str]] = {}
    client_sites: dict[str, list[int]] = {}
    for path in sorted(recording_root.rglob("*.py")):
        relative = path.relative_to(_PACKAGE_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            else:
                names = []
            for name in names:
                parts = name.split(".")
                if (
                    parts[0] in _RECORDING_FORBIDDEN_IMPORTS
                    or (parts[0] == "opcua_workbench" and len(parts) > 1 and parts[1] == "opcua")
                    or (parts[0] == "opcua_workbench" and len(parts) > 1 and parts[1] == "gui")
                ):
                    offenders.setdefault(relative, []).append(name)
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "Client"
            ):
                client_sites.setdefault(relative, []).append(node.lineno)
    assert offenders == {}, f"recording/ must stay device-free, Qt-free and asyncio-free: {offenders}"
    assert client_sites == {}, f"recording/ must never construct a client: {client_sites}"


def test_every_send_requires_an_authority() -> None:
    """Every sending function states its authority: keyword-only, no default."""
    for name in (
        "send_prepared_write",
        "send_prepared_call",
        "write_variable",
        "call_method",
        "restore_value",
        "condition_action",
        "refresh_conditions",
        "send_prepared_attribute_write",
        "write_attribute_value",
    ):
        parameter = inspect.signature(getattr(write_service, name)).parameters.get("authorization")
        assert parameter is not None, f"{name} must state the authority it sends under"
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, f"{name}: authorization must be keyword-only"
        assert parameter.default is inspect.Parameter.empty, f"{name}: authorization must not have a default"


@pytest.mark.parametrize("name", ["history_update", "send_prepared_history_update"])
def test_history_update_requires_an_authority(name: str) -> None:
    """The dormant HistoryUpdate senders already state their authority."""
    parameter = inspect.signature(getattr(history_service, name)).parameters.get("authorization")
    assert parameter is not None, f"{name} must state the authority it sends under"
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, f"{name}: authorization must be keyword-only"
    assert parameter.default is inspect.Parameter.empty, f"{name}: authorization must not have a default"


def test_pure_modules_do_not_import_the_protocol_or_gui_layer() -> None:
    """The pure core may never reach into opcua/, gui/ or recording/."""
    forbidden_roots = {"opcua", "gui", "recording", "demo"}
    offenders: dict[str, list[str]] = {}
    for module_name in _PURE_MODULES:
        module_path = _PACKAGE_ROOT / (module_name.removeprefix("opcua_workbench.").replace(".", "/"))
        files = [module_path / "__init__.py"] if module_path.is_dir() else [Path(str(module_path) + ".py")]
        for file in files:
            if not file.exists():
                continue
            tree = ast.parse(file.read_text(encoding="utf-8"), filename=str(file))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    parts = node.module.split(".")
                    if parts[0] == "opcua_workbench" and len(parts) > 1 and parts[1] in forbidden_roots:
                        offenders.setdefault(file.name, []).append(node.module)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        parts = alias.name.split(".")
                        if parts[0] == "opcua_workbench" and len(parts) > 1 and parts[1] in forbidden_roots:
                            offenders.setdefault(file.name, []).append(alias.name)
    assert offenders == {}, f"pure modules must not import the protocol/GUI layers: {offenders}"
