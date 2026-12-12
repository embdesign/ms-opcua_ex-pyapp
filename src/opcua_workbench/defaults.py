"""Numeric and textual defaults shared by the domain, documents and the GUI.

One definition per fact: a page, a saved document and a normalised config must
agree, so no module repeats these literals.

This module is Qt-free and asyncua-free.
"""

from __future__ import annotations

#: Endpoint the connection form starts with.
DEFAULT_ENDPOINT_URL = "opc.tcp://127.0.0.1:4840"

#: Client identity presented in the OPC UA application description.
CLIENT_APPLICATION_NAME = "OPC UA Workbench"
DEFAULT_APPLICATION_URI = "urn:opcua-workbench:client"

#: Connection budgets (seconds / milliseconds) used by ``ConnectionSettings``.
DEFAULT_CONNECT_TIMEOUT_S = 10.0
DEFAULT_REQUEST_TIMEOUT_S = 10.0
DEFAULT_SESSION_TIMEOUT_MS = 600_000
DEFAULT_SECURE_CHANNEL_TIMEOUT_MS = 3_600_000
RECONNECT_MAX_DELAY_S = 30

#: Browse bounds. A single node must not be able to turn one expansion into an
#: unbounded read, and the tree keeps a hard row budget.
DEFAULT_MAX_REFERENCES_PER_NODE = 2_000
DEFAULT_BROWSE_BATCH_SIZE = 50
DEFAULT_MAX_TREE_ROWS = 20_000

#: Reference type used by the browser: HierarchicalReferences (i=33).
DEFAULT_REFERENCE_TYPE_ID = "i=33"

#: Rows the log dock keeps in memory; older entries are dropped, never silently
#: reordered.
DEFAULT_LOG_KEEP_ROWS = 5_000

#: Recent endpoints offered by the connection form.
MAX_RECENT_ENDPOINTS = 10

#: Named layouts: a name is a short label, not a path.
MAX_LAYOUT_NAME_LENGTH = 60
DEFAULT_LAYOUT_NAME = "default"

#: Values accepted by ``AppSettings.theme``.
THEMES = ("dark", "light")
DEFAULT_THEME = "dark"
