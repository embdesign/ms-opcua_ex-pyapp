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
import subprocess
import sys
from pathlib import Path

import pytest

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
    "opcua_workbench.compare",
    "opcua_workbench.reporting",
    "opcua_workbench.trend",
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
#: The demo server writes its own local model and is never a client.
_SEND_EXEMPT_PREFIXES = ("demo/",)
_SEND_ATTRIBUTES = ("write_value", "call_method")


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
