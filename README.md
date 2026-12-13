# OPC UA Workbench (`ms-opcua_exqn-pyapp`)

A greenfield desktop OPC UA engineering workbench for Windows and Linux: the workflow
breadth of the OPC UA Explorer, durable recording with offline analysis, and VS
Code-like workbench ergonomics (activity bar, dockable panels, split editors, command
palette, themes).

- Product contract and delivery phases: [`PROMPT.md`](PROMPT.md)
- Working rules for humans and agents: [`AGENTS.md`](AGENTS.md)
- Agent workflow (roles, skills, validation): [`docs/agent-workflow.md`](docs/agent-workflow.md)

The application is being built phase by phase per `PROMPT.md`.

Status: **Phase 6 in progress (release hardening and native bundles)**. Phase 2 is complete and reviewed: the connect →
browse → inspect → disconnect vertical slice works end to end (GUI pages, docks,
themes, demo server), and the read-only engineering workflows are in place:
graph-aware browsing and node inspection, bounded address-space downloads,
JSON/CSV/NodeSet2 export and import, snapshot comparison, server diagnostics, live
monitoring, events, condition-state reads, history reads, trends, functional checks
and JSON/HTML reports. Phase 3 is complete: the window is a
**multi-session shell** — `gui/session_workspace.py` owns one session's eleven
pages (Connection, Server, Address space, Live monitor, Events, History, Write &
call, Tests, Sequences, Export, Recording) and its own service, and the shell
hosts any number of them in the
**editor grid**
(`gui/editor_grid.py`: splitter panes of tabbed session editors — split an editor
right, toggle the orientation, focus the next pane, and two sessions sit side by
side, each with its own subscription) plus the window-level pages **All monitors**,
**Compare**, **Logs & reports** and **Recordings** behind a 15-button
activity bar. The Inspector dock follows the active session. Panels register in a
**dock registry** and the arrangement is saved as **named layouts** (View →
Layouts): a versioned, machine-local document that survives a second window,
recovers honestly from a corrupt or newer file, carries the pane arrangement,
and never touches a session when applied. Menus, the **command palette**
(`Ctrl+Shift+P`) and the shortcut-conflict report all read one
**command registry** (`shortcuts.py`), and the searchable **settings editor**
(View → Settings…) renders the **settings registry** — every persisted setting
described once, validated on apply, with managed keys shown read-only. Every
data table is a bounded **model/view** table (`gui/models_table.py`): the
notification logs keep their **Keep rows** bound inside the model, name the
rows they dropped, and repaint on a coalesced timer instead of per
notification. The Connection page is the session's honest status surface: a
**recent-endpoint picker** that only fills the URL, an **auto-reconnect**
choice whose *connect-time* value decides how a dropped link reads —
`Link lost · reconnecting…` while the client retries, `Link lost (state)`
when it does not, never a connected chip — and an inline error label that
names a refused connect. The File menu saves and loads **projects**
(Ctrl+S / Ctrl+O): every session's connection profile and editor state in one
versioned, secret-free document; loading replaces the sessions, restores their
editors, and connects, subscribes and sends nothing. The keyboard is a first-class
route through the window: **F6** walks the activity bar, the editors and the visible
docks, **Alt+1…9** jump to the pages (the View menu and the palette carry the same
commands, and the shipped keymap reports no conflicts), and **focus memory**
(`gui/focus.py`) returns the caret to the widget you left when a page or layout
comes back. Every glyph-only button, dock, chip, status label and table carries an
**accessible name** a screen reader can read, and a window whose saved position sits
on a monitor that is gone is clamped back into a live screen instead of opening
off-desktop. Phase 4 adds **recording and offline analysis**: `recording/` is a
pure SQLite storage core (no `asyncua`, no Qt — it can never contact a device)
with one writer thread, a bounded queue and **drop-newest backpressure whose loss
is persisted as gap evidence**, so `committed + dropped == offered` always holds and
a drop is never silent. Every committed transaction writes its own **batch witness**,
which is what a SIGKILL durability test verifies after reopening the file; a
`partial` segment says so. The session's **Recording** page starts and stops a
recording (hiding a panel never stops one, and the status line names the drop
counter and gap count); the window's **Recordings** library opens a file offline for
queries, **replay** (labelled *from the recording, not the device*), trends and
JSON/CSV export, and retention is **manual by default** — the shipped settings never
delete anything you recorded. Secrets are redacted before a row is ever queued. The
format is documented in [`docs/recording-format.md`](docs/recording-format.md), and
it makes no lossless, power-loss, encryption or historian claim. Phase 5 adds
**guarded operations**: typed value and metadata writes, method calls, node
management, bounded `FileType` transfers, `HistoryUpdate` and the five condition
methods — each behind the guarded-operations master enable (Settings → 'Allow
guarded operations', off by default) **and** its own confirmation, with a read-back
reported as evidence rather than proof, and four guarded headless CLIs
(`opcua-wb-write`/`nodes`/`file`/`sequence`) over the same single send paths. The Qt-free headless CLIs over the same services:

```bash
uv sync
uv run opcua-workbench        # launch the GUI
uv run opcua-wb-demo-server   # a local demo server to connect to
uv run pytest                 # run the test suite

uv run opcua-wb-export --help       # headless NodeSet2/JSON/CSV export
uv run opcua-wb-compare --help      # headless comparison of two servers
uv run opcua-wb-read --help         # headless attribute read
uv run opcua-wb-monitor --help      # headless live data-change monitor
uv run opcua-wb-events --help       # headless live/stored events, guarded condition calls
uv run opcua-wb-conditions --help   # headless alarm summary (read-only)
uv run opcua-wb-history --help      # headless history read + confirmed HistoryUpdate
uv run opcua-wb-status --help       # headless ServerStatus/diagnostics read
uv run opcua-wb-check --help        # headless functional checks + guarded write/call
uv run opcua-wb-write --help        # headless guarded single write (needs --confirm)
uv run opcua-wb-nodes --help        # headless guarded node create/delete/re-label (needs --confirm)
uv run opcua-wb-file --help         # headless device-file read / guarded write (needs --confirm)
uv run opcua-wb-sequence --help     # headless run of a sequence document (guarded run needs --confirm)

uv run python scripts/benchmark_recording.py   # operator-run recording benchmark
```

The guarded CLIs (`write`, `nodes`, `file`, and a real `sequence` run) send only
with `--confirm` **and** the guarded-operations master enable (Settings → 'Allow
guarded operations'); a preview or a `--dry-run` stays available while it is off.

Phase 6 (release hardening and native bundles) is underway: `.github/workflows/ci.yml`
runs the gates (ruff, the pure-module mypy gate, customization validation and CLI
registration; the unit suite on a Python 3.11–3.13 matrix; the full Linux suite with
the Qt runtime libraries installed; and the unit suite on Windows), and
`package.yml`/`release.yml` build and smoke-test native one-folder bundles with
PyInstaller on Linux and Windows — the windowed GUI plus the Qt-free
`opcua-wb-export` and `opcua-wb-compare` console apps (see `packaging/README.md`;
the demo server and the guarded CLIs are deliberately left unbundled). The remaining
Phase 6 work is the operator's manual native-platform checks (docking, rendering,
certificate, recording, shutdown) and the tagged release itself, per `PROMPT.md`.
