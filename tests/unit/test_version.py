"""The installed distribution metadata and the package version agree."""

from __future__ import annotations

from importlib.metadata import version

from opcua_workbench import DISTRIBUTION_NAME, __version__


def test_version_comes_from_distribution_metadata() -> None:
    assert __version__ == version(DISTRIBUTION_NAME)
