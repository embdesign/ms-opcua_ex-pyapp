"""Frozen entry point for ``opcua-wb-export``, the headless bounded download.

It is Qt-free by design (the command never creates a ``QApplication``), which is
why it is built as its own bundle: an address space can be exported on a machine
with no display server, and the archive stays much smaller.
"""

from __future__ import annotations

from opcua_workbench.cli_export import main

if __name__ == "__main__":
    raise SystemExit(main())
