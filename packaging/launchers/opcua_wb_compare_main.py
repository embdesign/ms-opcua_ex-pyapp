"""Frozen entry point for ``opcua-wb-compare``, the offline snapshot comparison.

It is Qt-free by design and never connects to a server, so it is the one bundle
that runs with neither Python nor a display: two saved snapshots are compared as
files.
"""

from __future__ import annotations

from opcua_workbench.cli_compare import main

if __name__ == "__main__":
    raise SystemExit(main())
