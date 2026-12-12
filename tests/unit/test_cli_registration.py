"""Entry points, modules and documentation stay in step."""

from __future__ import annotations

import tomllib
from importlib import import_module
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {"opcua-workbench", "opcua-wb-demo-server"}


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
