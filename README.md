# OPC UA Workbench

A desktop OPC UA client for engineering work, built with Python, PySide6 and `asyncua`.
It opens a dockable workbench, browses an address space lazily, and shows every attribute with its
own status instead of pretending an unreadable fact is empty.

**Status: Phase 5 in progress** — connect → browse → inspect works against the bundled demo server,
and the read-only engineering workflows (bounded download, JSON/CSV/NodeSet2 export/import,
comparison, diagnostics, live monitor, live events, condition state, history, trends, checks and
reports) are in place. Phase 4 (recording) is complete: a versioned SQLite WAL document, the
tap that turns observations into rows, a **Recording** editor (press **Recording…** on the Sessions
page) whose document records the session's monitor values and events, a replay of that document
(pause, seek, 0.5×–10× speed) that reads the file only and never contacts a server, a streamed
JSON/CSV export whose coverage block names its gaps, and a **Recordings** library whose retention is
off by default and removes only the files of a plan you confirm. Phase 5 has started: the one write
path types a value or a method's arguments from the server itself, previews it, sends exactly once
and reads the value back as evidence, and the guarded **Write & call** page (`Alt+7`) sends only
after you enable "Allow guarded operations" (off by default) and confirm each single write or call.
Sequences are documents (`opcua-workbench-sequence`): a dry run describes them without a session,
and the **Sequences** page loads a document, dry-runs it, and runs it behind the same master enable
and its own confirmation; a run takes its gate, performs its steps once each through that same
write path, always releases the gate and can be cancelled. **Node management** (`Alt+8`) previews
adding one Object or Variable with an explicit NodeId and deleting one node (its children are not
deleted), behind the same master enable and its own confirmation. The **Write & call** page also
previews and writes one metadata attribute (`Description`, `DisplayName` or `BrowseName`) with
read-back evidence. File transfers, explicit restore and the headless write commands are not built
yet.

## Requirements

- Python 3.11–3.13
- Linux x64 or Windows 10/11 x64
- A reachable OPC UA server (the demo server below needs nothing)

## Install and run

```bash
uv sync
uv run opcua-workbench
```

Machine checks:

```bash
uv run opcua-workbench --version                                  # prints the version, no window
QT_QPA_PLATFORM=offscreen uv run opcua-workbench --self-check     # starts and exits through shutdown
```

## Five-minute walkthrough

1. Start the demo server in a terminal:

   ```bash
   uv run opcua-wb-demo-server --port 4840
   ```

   It prints `Demo server listening on opc.tcp://127.0.0.1:4840`.

2. Start `uv run opcua-workbench`.
3. In **Sessions**, press **Discover endpoints**, then **Connect**. The status line names the server,
   the endpoint and the identity actually used (`None/None`, anonymous).
4. The **Address space** page opens and browses `i=85`. Expand `Line1` and select `Temperature`.
5. The **Inspector** dock shows the attributes, the value (`21.5`), the timestamps and the ValueRank
   (`-1 (scalar)`). Selecting `Samples` shows `0 (one or more dimensions)` — OPC UA ValueRank 0 is
   not a scalar.
6. Press **Disconnect**. The tree is cleared; nothing is sent afterwards.

### Download and export

1. With a session connected, press **Download & export…** on the Address space page.
2. Set the node budget and depth limit, and tick **Read values** / **Read descriptions** if you want
   them (they cost extra reads and are off by default).
3. Press **Download**. The status line names the budget before it starts and the outcome after; a
   node limit, a depth cut, a refused node or a cancellation is stated, never hidden.
4. **Export JSON…**, **Export CSV…** or **Export NodeSet2…** writes the snapshot. The JSON summary
   carries `complete`, `limits_hit`, `cancelled`, `nodes_inaccessible` and `references_not_included`,
   so a partial observation cannot be mistaken for an inventory; the NodeSet2 file carries a comment
   with the same budget and skips any node class it cannot express.

### Compare two snapshots

1. Open the **Compare** activity and load a reference and a candidate snapshot — JSON or NodeSet2
   (`.xml`).
2. Choose the compared facts (values, descriptions, references); the scope line always states it.
3. Press **Compare**. The summary and the warning list come first: different start nodes, a
   partial snapshot or unread values mean **not like-for-like**, and the table is labelled
   accordingly.
4. **Export report…** writes the versioned comparison JSON, including the scope and warnings.

### Server status

With a session connected, press **Server status…** on the Sessions page. The editor reads
ServerStatus, BuildInfo and OperationLimits once and shows each field with its status: a standard
node the server answers with a Null value is shown as **not stated**, never as zero or false.
**Refresh** re-reads; **Export snapshot…** writes the versioned JSON observation.

### Live monitor

1. With a session connected, select a node in the Address space and press **Monitor…**. The **Live
   monitor** editor opens with that node in its list; add or remove further nodes there.
2. Press **Start**. One data-change subscription is created for the session; the status line names
   the interval it uses and the per-item line lists every node the server refused with its status.
3. Samples arrive with their value, status and both timestamps. The table keeps a bounded number
   of rows (the oldest are dropped, and the Options row names that bound when it is not the
   default); **Clear** empties it.
4. **Stop** unsubscribes and deletes the subscription. Disconnecting does the same, and a sample is
   never a claim that the device is healthy: a refused item stays refused, and no retry happens.

### Live events

1. With a session connected, press **Events…** on the Sessions page. The **Live events** editor
   opens on the Server object (`i=2253`), the notifier most servers emit from; change the node if
   your server uses another event source.
2. Press **Start**. One event subscription is created for the session; the status line names the
   interval and queue depth it uses, and a node the server refuses is reported with its StatusCode.
3. Every notification adds a row (received time, event time, severity, source, message, type).
   Selecting a row shows **every field the server sent**, including nested ones such as
   `AckedState/Id`; a field the server left empty reads *not stated*, never zero.
4. **Stop** unsubscribes and deletes the subscription, and disconnecting does the same. Events
   arrive only if the server emits them — the page never polls and never retries.

### Condition state

1. Select a condition node in the Address space (or type its NodeId as the start node) and press
   **Condition state…**.
2. The editor reads the standard components once — `AckedState`, `ConfirmedState`, `EnabledState`
   with their Boolean `Id`, and `Retain` — and shows each fact separately. A component the node
   does not have reads **not exposed**, never `false`, and a component that could not be read
   names its StatusCode below the table.
3. **Refresh** re-reads the same node. Nothing is tracked, subscribed or written: the state is only
   what the server answered at that moment.

### History

1. Select a node with history in the Address space and press **History…**.
2. The editor reads **all stored values** by default, bounded by the value count; tick **Limit to a
   time window** to narrow it, or press **Last hour**.
3. Each row carries the value, its own status and the timestamp the server stored. Below the table
   the page names every limit: a refused window, an empty window (which is *not* proof that the
   node has no history), a result that reached the value bound, or a continuation point the server
   left unread.
4. **Refresh** re-reads the same request. Nothing is written and nothing is polled. The chart below
   the table plots the single numbers of the same read (never a second query); a value that is not
   one number is counted as skipped, and a read without timestamps is plotted in row order.

### Checks and reports

1. With a session connected, press **Checks…** on the Sessions page. Six read-only checks run once:
   the connection, `ServerStatus.State`, the namespace array, browsing Objects, reading a
   BrowseName and reading one variable value.
2. Each row states *passed*, *failed* (with the server's StatusCode) or *skipped* (with the reason);
   nothing is written, retried or assumed.
3. **Export JSON…** or **Export HTML…** writes the versioned `opcua-workbench-check-report`
   document. Every HTML value is escaped.

## What this build deliberately does not do

- No explicit restore, FileType transfer or HistoryUpdate yet. Value writes, metadata writes
  (Description, DisplayName, BrowseName), method calls and node management exist only through the
  guarded Write & call, Sequences and Node management pages (master enable off by default, one
  confirmed send each); a delete never cascades to children and a namespace-0 node is refused.
  NodeSet2 import restores the model a document describes — nodes, classes, names, references —
  never values and never an endpoint.
- No secure connection yet: endpoint discovery and selection exist and a secure request is refused
  rather than downgraded, but the certificate-approval dialog arrives with the security work.

## Layout and settings

The **Log** dock is a bounded model-backed view: it keeps the newest lines (5 000 by default) and
its count line names how many older ones it dropped, so a silent truncation cannot happen. The filter
narrows what is already captured — it never re-reads or re-runs anything.

Settings and named layouts are machine-local, in the per-user configuration directory
(`~/.config/opcua-workbench` on Linux, `%APPDATA%\opcua-workbench` on Windows). A layout records
dock geometry only. A project document records endpoints, start nodes and the open page — never
credentials and never geometry. **Hiding a panel, loading a layout or opening a project never
connects, disconnects or subscribes.**

### Several sessions

**File → New session** (`Ctrl+N`) adds a session and makes it active; **View → Switch to the next /
previous session** moves between them, and every page then acts on the active session. Creating or
switching a session connects nothing — press **Connect** on the Sessions page for the session you
want to use.

Each session gets **its own page set**: the Sessions editor, the Address space page and every tool
editor (server status, export, monitor, events, condition state, history, checks) belong to that
session and are keyed by it, so a split pane can show two sessions side by side without sharing state.
Switching the active session switches which page set the window pages reach.

### Projects

**File → Save the project** (or `Ctrl+S`) writes a small JSON document with the session's endpoint,
its start node and the page that was open. **File → Open a project…** (`Ctrl+O`) fills those fields
back in and opens the recorded page — it never discovers, connects, subscribes or sends anything, and
it never reads a password. Geometry and settings stay machine-local, so the same project works on
another machine without carrying window state; a file written by a newer build is refused by name.

### Commands and the palette

Press `Ctrl+Shift+P` (or use **Help → Show all commands…**) to open the command palette: it filters
every command of this build by name, category or id and runs the highlighted one. The File, View, Go
and Help menus and the key bindings (`Alt+1`…`Alt+6` jump to the first six activities) all come from
the same registry, so a command the palette lists is exactly a command a menu offers; two commands
sharing a chord are reported by the registry, never silently rebound. `F6` and `Shift+F6` walk focus
through the activity bar, the active page and the visible docks (a hidden dock is skipped), and every
region and data view carries an accessible name for screen readers.

### Settings editor

The **Settings** activity shows this installation (version, configuration directory, layouts file,
trust store) and a searchable editor over every persisted setting. **Show advanced** reveals the
ones that normally stay out of the way; the filter matches keys, titles and descriptions. Pick a
setting, change its value and press **Apply**: a choice or a boolean is validated, a rejected value
names itself and nothing is written, and a *managed* row (recent endpoints, profiles, the last
activity/layout/project) is read-only because only the code that owns it changes it. The theme
(dark, light or **System**, which follows the OS colour scheme while the window runs) is applied
immediately; every other setting is read when it is next used.

## Architecture

| Layer | Modules | Rule |
|---|---|---|
| Domain | `models/`, `config.py`, `defaults.py`, `project.py`, `layouts.py`, `errors.py`, `logging_setup.py`, `operator_text.py` | no `asyncua`, no Qt |
| Protocol | `opcua/client_factory.py`, `node_reader.py`, `security.py`, `service.py` | one client construction site; one composition root |
| GUI | `gui/async_runner.py`, `shell.py`, `editor_grid.py`, `browser_model.py`, `pages/` | one asyncio bridge; widgets never await |

`tests/unit/test_layer_boundaries.py` enforces the rules in subprocesses.

## Tests

```bash
uv run pytest tests/unit -q      # fast, network- and Qt-free
uv run pytest -q                 # full suite, offscreen Qt and demo servers
uv run ruff check src tests scripts
uv run mypy
python3 scripts/validate_customizations.py
```

## License

MIT.
