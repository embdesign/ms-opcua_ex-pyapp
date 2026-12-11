"""The published version comes from the installed distribution metadata."""

from __future__ import annotations

import tomllib
from pathlib import Path

import opcua_workbench

_PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def test_version_matches_pyproject() -> None:
    data = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    declared = data["project"]["version"]
    assert opcua_workbench.__version__ == declared, (
        "bump the version in pyproject.toml and run `uv sync`; the package reads it from metadata"
    )


def test_version_is_not_the_source_tree_fallback() -> None:
    assert not opcua_workbench.__version__.endswith("+unknown"), (
        "the distribution is not installed in this environment - run `uv sync`"
    )
