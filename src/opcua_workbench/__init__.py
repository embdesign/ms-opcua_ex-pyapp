"""OPC UA Workbench — dockable multi-session OPC UA engineering client.

The public version is read from the installed distribution metadata, so
``pyproject.toml`` + ``uv sync`` is the only place to bump it
(``tests/unit/test_version.py`` asserts the two agree).
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

__all__ = ["__version__"]

try:
    __version__ = version("opcua-workbench")
except PackageNotFoundError:  # pragma: no cover - source tree without install
    __version__ = "0.0.0+unknown"
