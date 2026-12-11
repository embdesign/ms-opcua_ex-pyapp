"""Guards against drift between the front ends and what the docs promise.

Every CLI is a *front end* over the services the GUI uses, so the set of commands
is an interface of the product: a module without an entry point is unreachable, an
entry point without a module breaks the installed console script, and a command
nobody documents does not exist for the operator. The headless ``opcua-wb-*`` CLIs
arrive with their phases; these tests tighten automatically as ``cli*.py`` modules
are added.
"""

from __future__ import annotations

import importlib
import inspect
import tomllib
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_PACKAGE_ROOT = _ROOT / "src" / "opcua_workbench"
_PYPROJECT = _ROOT / "pyproject.toml"
_README = _ROOT / "README.md"
_AGENTS = _ROOT / "AGENTS.md"


def _scripts() -> dict[str, str]:
    with _PYPROJECT.open("rb") as handle:
        return dict(tomllib.load(handle)["project"]["scripts"])


def _cli_modules() -> set[str]:
    return {path.name for path in _PACKAGE_ROOT.glob("cli*.py")} - {"__init__.py"}


def test_every_cli_module_has_an_entry_point() -> None:
    modules = _cli_modules()
    if not modules:
        pytest.skip("headless CLIs arrive with their phases (PROMPT.md)")
    registered = {
        target.split(":")[0].rsplit(".", 1)[-1] + ".py"
        for target in _scripts().values()
        if target.startswith("opcua_workbench.cli")
    }
    assert registered == modules, (
        "every headless front end needs a [project.scripts] entry point (and the other way round): "
        f"unregistered={sorted(modules - registered)} missing_module={sorted(registered - modules)}"
    )


@pytest.mark.parametrize("name,target", sorted(_scripts().items()))
def test_every_entry_point_resolves_to_a_callable_main(name: str, target: str) -> None:
    module_name, _, attribute = target.partition(":")
    if module_name.startswith("opcua_workbench.gui"):
        # The desktop entry point imports PySide6; skip where the Qt runtime
        # libraries are missing (the CI unit job), like the reference project.
        try:
            importlib.import_module("PySide6.QtGui")
        except ImportError:  # pragma: no cover - host dependent
            pytest.skip("Qt runtime libraries are not installed")
    module = importlib.import_module(module_name)
    entry = getattr(module, attribute, None)
    assert callable(entry), f"{name} points at {target}, which is not callable"
    if module_name.startswith("opcua_workbench.cli"):
        # A CLI's `main` takes an optional argv list so tests can drive it.
        parameters = list(inspect.signature(entry).parameters)
        assert parameters[:1] == ["argv"], f"{name}: main() must accept argv for headless tests"


def test_every_command_is_named_in_the_readme_and_agents_file() -> None:
    readme = _README.read_text(encoding="utf-8")
    agents = _AGENTS.read_text(encoding="utf-8")
    missing_readme = [name for name in _scripts() if name not in readme]
    missing_agents = [name for name in _scripts() if name not in agents]
    assert not missing_readme, f"README.md does not mention: {missing_readme}"
    assert not missing_agents, f"AGENTS.md does not mention: {missing_agents}"
