"""OPC UA Workbench.

The version is read from the installed distribution metadata, so ``pyproject.toml``
(plus ``uv sync``) is the only place it is edited. A frozen bundle must copy the
metadata or this falls back to ``0.0.0+unknown``.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

DISTRIBUTION_NAME = "opcua-workbench"

try:  # pragma: no cover - exercised only by a broken/absent installation
    __version__ = version(DISTRIBUTION_NAME)
except PackageNotFoundError:  # pragma: no cover
    __version__ = "0.0.0+unknown"

__all__ = ["DISTRIBUTION_NAME", "__version__"]
