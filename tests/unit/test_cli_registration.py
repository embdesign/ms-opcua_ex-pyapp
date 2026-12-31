"""Entry points, modules and documentation stay in step."""

from __future__ import annotations

import re
import tomllib
from importlib import import_module
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {
    "opcua-workbench",
    "opcua-wb-demo-server",
    "opcua-wb-export",
    "opcua-wb-compare",
    "opcua-wb-read",
    "opcua-wb-status",
    "opcua-wb-check",
    "opcua-wb-conditions",
    "opcua-wb-history",
    "opcua-wb-monitor",
    "opcua-wb-events",
    "opcua-wb-write",
    "opcua-wb-nodes",
    "opcua-wb-file",
    "opcua-wb-sequence",
}


def _scripts() -> dict[str, str]:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return dict(data["project"]["scripts"])


def test_the_expected_entry_points_exist() -> None:
    assert set(_scripts()) >= EXPECTED


def test_every_entry_point_resolves_to_a_callable_main() -> None:
    for name, target in _scripts().items():
        module_name, _, attribute = target.partition(":")
        assert module_name and attribute, f"{name} has no module:callable target"
        module = import_module(module_name)
        main = getattr(module, attribute)
        assert callable(main), f"{name} target {target} is not callable"


def test_every_entry_point_is_documented() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for name in EXPECTED:
        assert name in readme, f"{name} is missing from README.md"
        assert name in agents, f"{name} is missing from AGENTS.md"


def test_every_headless_module_is_a_registered_entry_point() -> None:
    """A ``cli_*`` module must be reachable as a command; no dangling adapters."""
    targets = set(_scripts().values())
    modules = sorted((REPO_ROOT / "src" / "opcua_workbench").glob("cli_*.py"))
    assert modules, "the headless commands are expected to exist"
    for path in modules:
        module_name = f"opcua_workbench.{path.stem}"
        assert any(target.startswith(module_name + ":") for target in targets), (
            f"{path.name} is not a registered console script"
        )
        assert hasattr(import_module(module_name), "build_parser")


def test_the_headless_commands_never_import_qt() -> None:
    """Every ``cli*`` module must stay Qt-free."""
    offenders = []
    for path in sorted((REPO_ROOT / "src" / "opcua_workbench").glob("cli*.py")):
        text = path.read_text(encoding="utf-8")
        if re.search(r"^\s*(from|import)\s+PySide6", text, re.MULTILINE):
            offenders.append(path.name)
    assert offenders == []
