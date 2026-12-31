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

#: Bounded address-space download (Phase 2). A download is a deliberate, budgeted
#: request: unlimited depth is the default because the node budget bounds it.
DEFAULT_DOWNLOAD_MAX_NODES = 20_000
MAX_DOWNLOAD_MAX_NODES = 200_000
DEFAULT_DOWNLOAD_MAX_DEPTH = 0  # 0 = no depth limit
MAX_DOWNLOAD_MAX_DEPTH = 64
DEFAULT_DOWNLOAD_BATCH_SIZE = 50
MAX_DOWNLOAD_BATCH_SIZE = 200
DEFAULT_DOWNLOAD_CONCURRENCY = 4
MAX_DOWNLOAD_CONCURRENCY = 16

#: Nodes per batched attribute Read. One request may carry MaxNodesPerRead
#: services, so the chunk stays well below the typical 1000-value limit.
DEFAULT_READ_ATTRIBUTE_CHUNK_NODES = 100

#: Rows kept per comparison bucket; counts stay complete when the listing stops.
DEFAULT_COMPARISON_MAX_DIFFERENCES = 2_000
MAX_COMPARISON_MAX_DIFFERENCES = 50_000
DEFAULT_COMPARE_DESCRIPTIONS = False

#: Raw history reads: one request per node with a bounded value count. A server
#: that has more values returns a continuation point, which the client reports
#: and releases instead of paging silently.
DEFAULT_HISTORY_NUM_VALUES = 1_000
MIN_HISTORY_NUM_VALUES = 1
MAX_HISTORY_NUM_VALUES = 100_000

#: Live monitoring (Phase 2). One user-started subscription; the bounds keep a
#: fast variable from turning one refresh into an unbounded redraw.
DEFAULT_PUBLISHING_INTERVAL_MS = 500.0
DEFAULT_SAMPLING_INTERVAL_MS = 250.0
MIN_PUBLISHING_INTERVAL_MS = 50.0
MAX_PUBLISHING_INTERVAL_MS = 60_000.0
MIN_SAMPLING_INTERVAL_MS = 50.0
MAX_SAMPLING_INTERVAL_MS = 60_000.0
DEFAULT_MONITOR_QUEUE_SIZE = 10
MAX_MONITOR_QUEUE_SIZE = 1_000
DEFAULT_MONITOR_KEEP_ROWS = 2_000
MIN_MONITOR_KEEP_ROWS = 100
MAX_MONITOR_KEEP_ROWS = 50_000

#: Live events (Phase 2). One user-started event subscription; the queue is the
#: server-side FIFO depth and the kept rows bound the client table.
DEFAULT_EVENT_QUEUE_SIZE = 20
MIN_EVENT_QUEUE_SIZE = 1
MAX_EVENT_QUEUE_SIZE = 1_000
DEFAULT_EVENT_KEEP_ROWS = 2_000
MIN_EVENT_KEEP_ROWS = 100
MAX_EVENT_KEEP_ROWS = 50_000

#: Recording writer (Phase 4): rows per transaction, the bounded queue that
#: decides when the newest row is dropped, and how often an idle writer flushes.
RECORDING_BATCH_ROWS = 200
RECORDING_MAX_PENDING_ROWS = 20_000
RECORDING_FLUSH_INTERVAL_S = 0.5
#: Rows a single replay or streamed export may hold, and how fast a replay may run.
RECORDING_MAX_REPLAY_ROWS = 100_000
RECORDING_MAX_REPLAY_SPEED = 100.0
#: Retention is off by default; these are the limits an operator may enable.
RECORDING_RETENTION_DAYS = 30.0
RECORDING_RETENTION_MEGABYTES = 500
RECORDING_RETENTION_MAX_DAYS = 3650.0
RECORDING_RETENTION_MAX_MEGABYTES = 1_000_000

#: Device-file transfers (Phase 5). A FileType transfer is a bounded sequence of
#: method calls: the total is capped before the first call and the chunk bounds one
#: Read/Write request, so a fast device cannot turn a transfer into an endless one.
DEFAULT_FILE_TRANSFER_BYTES = 65_536
MAX_FILE_TRANSFER_BYTES = 1_048_576
DEFAULT_FILE_CHUNK_BYTES = 4_096
MAX_FILE_CHUNK_BYTES = 65_536
MAX_FILE_READ_BACK_BYTES = 4_096

#: Named layouts: a name is a short label, not a path.
MAX_LAYOUT_NAME_LENGTH = 60
DEFAULT_LAYOUT_NAME = "default"

#: Values accepted by ``AppSettings.theme``. ``system`` follows the OS colour
#: scheme and re-applies when the platform reports a change.
SYSTEM_THEME = "system"
THEMES = (SYSTEM_THEME, "dark", "light")
DEFAULT_THEME = "dark"
