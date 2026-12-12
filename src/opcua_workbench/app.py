"""Entry point shared by the console script and ``python -m opcua_workbench``.

Importing the GUI (and therefore Qt) happens inside :func:`main` so that the
Qt-free entry points and the unit test suite never load PySide6.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    """Start the workbench GUI."""
    from .gui.app import main as gui_main

    return gui_main(argv)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
