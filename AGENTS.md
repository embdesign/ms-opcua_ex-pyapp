# AGENTS.md — working rules for this repository

Scope: this repository (`ms-opcua_exqn-pyapp` / distribution `opcua-workbench`, package
`opcua_workbench`). Read this before changing code. Record only facts verified in this tree.

The product contract and delivery phases live in `PROMPT.md`. The agent workflow (roles,
skills, validation) lives in `docs/agent-workflow.md`. The reference project
`/home/user/wdr/py/ms-opcua-pyapp` (OPC UA Explorer) is **read-only**: copy proven
patterns from it, never import it, never edit it. The DCP project is likewise untouched.

## Project facts

- Python `>=3.11,<3.14`; managed with **uv** + `pyproject.toml` (hatchling, `src/` layout).
- Runtime pins (installed and verified): `asyncua==2.1.0`, `PySide6==6.11.3`
  (6.12.0 aborts the process after a few thousand `QTreeWidgetItem` rows — do not
  upgrade without the stability reproducer), `cryptography==50.0.2`. Optional extra
  `validation` = `lxml`. Recording uses the stdlib `sqlite3` module (WAL mode, Phase 4).
- Platforms: Windows 10/11 x64 and mainstream Linux x64. No macOS support promised.
- Entry points: GUI `opcua-workbench` (`gui/app.py:main`), demo server
  `opcua-wb-demo-server` (`demo/demo_server.py:main`). The headless Qt-free CLIs
  `opcua-wb-*` are added with their phases; `tests/unit/test_cli_registration.py`
  guards that every `cli*.py` module, entry point and doc mention stay in step.
  The version is read from the installed distribution metadata; `pyproject.toml` +
  `uv sync` is the only place to bump it.
- Status: **Phase 6 in progress (release hardening and native bundles)** — Phase 2 is complete:
  the pure domain, protocol layer, composition root, demo server and the
  read-only engineering services are implemented and tested (bounded downloads,
  JSON/CSV/NodeSet2 export/import, comparison, server diagnostics, live
  monitoring, events, condition-state reads, history reads, trends, functional
  checks and JSON/HTML reports). Phase 3 is complete: the window is a
  **multi-session shell**:
  `gui/session_workspace.py` (`SessionWorkspace`) owns one session's eleven pages
  (Connection, Server, Address space, Live monitor, Events, History, Write & call,
  Tests, Sequences, Export, Recording) and its own service, and `gui/main_window.py` hosts any number of them
  in the **editor grid** (`gui/editor_grid.py`: `EditorGridController` — a
  `QSplitter` of `EditorGroup` panes, each a closable tab bar over a stack of
  session editors; the central `QStackedWidget` shows
  `grid | All monitors | Compare | Logs & reports | Recordings`) plus the window-level pages
  **All monitors** (`gui/tabs/unified_monitor_tab.py`),
  **Compare**, **Logs & reports** (`gui/tabs/logs_tab.py`) and **Recordings** behind a
  15-button activity bar; the Inspector dock follows the active session via
  `set_service`. Menus, the **command palette** (`Ctrl+Shift+P`) and the
  shortcut-conflict report all consume one `CommandRegistry`
  (`shortcuts.py`/`gui/command_palette.py`), and the searchable **settings
  editor** (`gui/settings_dialog.py`) renders `settings_registry.py`.
  The graph-aware browser (`gui/tabs/browser_tab.py`) is the
  full inspection tree. The Connection page carries the **recent-endpoint
  picker** (fills the URL only), the **auto-reconnect** choice and a
  connection-state observer that reports a dropped link honestly, and the File
  menu saves/loads **projects** (`project.py` documents through the window's
  `project_state`/`open_project`). The Qt-free CLIs `opcua-wb-export`, `opcua-wb-compare`,
  `opcua-wb-read`, `opcua-wb-monitor`, `opcua-wb-events`, `opcua-wb-conditions`,
  `opcua-wb-history`, `opcua-wb-status`, `opcua-wb-check`, `opcua-wb-write`,
  `opcua-wb-nodes`, `opcua-wb-file` and `opcua-wb-sequence` are thin front ends
  over the same services. `cli_events.py` is the Events twin (live events, stored
  events, unguarded ConditionRefresh, and the guarded condition calls
  `--acknowledge`/`--condition-action` which need `--condition`, `--confirm` **and**
  the master enable); `cli_history.py` is the History twin (a bounded raw/aggregate
  read, and the guarded `--update insert|replace|delete` which needs `--confirm`
  **and** the master enable and prints the versioned `opcua-wb-history-update`
  document); `cli_check.py` is the Tests twin (the bounded read-only suite, and
  the guarded `--include-writes --write/--call/--restore` checks which need
  `--confirm` **and** the master enable); `cli_write.py` is the Write & call
  value twin (preview always, one confirmed write with read-back and optional
  `--restore`), `cli_nodes.py` the node twin (one `--create`/`--delete`/`--attribute`
  change), `cli_file.py` the device-file twin (an unguarded read, a guarded
  `--input` upload) and `cli_sequence.py` the Sequences twin (an always-available
  `--dry-run`, a real run behind `--confirm`); each guarded send needs the master
  enable **in addition to** `--confirm` through the module's `_master_enabled()`
  seam, and a refusal names the setting and sends nothing.
  The Events page (`gui/tabs/events_tab.py`, `Alt+5`) exposes the **unguarded**
  ConditionRefresh and on-demand condition-state reads, plus the five **guarded**
  condition method buttons (Acknowledge/Confirm/Enable/Disable/AddComment) on the
  one selected event — each a single confirmed `client_service.condition_action`
  call resolved by standard browse name, gated behind the same master enable.
  `history_service`'s HistoryUpdate and
  `write_service`'s write/call send paths, `node_management`'s
  AddNodes/DeleteNodes, `file_transfer`'s FileType transfers and
  `sequence_runner`'s device-neutral runner are implemented, unit-tested and
  reachable through the guarded `client_service` façade
  (`write_preview`/`write_node_value`, `call_preview`/`invoke_method`,
  `attribute_write_preview`/`write_attribute_value`,
  `node_create_preview`/`create_node`/`delete_node`,
  `read_device_file`/`write_device_file`, `history_update_preview`/`write_history`,
  `condition_action`, `run_sequence`/`release_sequence_gate`). The **Write & call**
  page (`gui/tabs/write_tab.py`, `Alt+7`) is the first guarded GUI surface: every
  send (value, metadata attribute, node create/delete, method call, device-file
  write) sits behind the **guarded-operations master enable**
  (`AppSettings.guarded_operations_enabled`, default **off**, described once in
  `settings_registry.py` as "Allow guarded operations"). While it is off the send
  controls are disabled, a banner names the setting
  (`operator_text.guarded_operations_disabled_text`), a programmatic call to a send
  handler still refuses and records a `guarded-operation`/`skipped` audit row, and
  the read-only previews (Read node, Read signature, Use current value/text, Read
  file) keep working; the settings dialog unlocks the page live through
  `WriteCallTab.refresh_master_enable`. Each send still asks for its own
  confirmation. The **Sequences** page (`gui/tabs/sequences_tab.py`, `Alt+9`) is the
  second guarded surface: it loads an operator-written `opcua-workbench-sequence`
  document, edits its `${name}` inputs, and **Run**/**Release gate now** sit behind
  the same master enable (a **Dry run** always stays available and sends nothing);
  a run or release records a `guarded-operation` audit row on the session recording
  and the page restores only its document path and inputs through the project
  (`sequence_state`/`apply_sequence_state` — loading a project never runs a
  sequence). The **History** page (`gui/tabs/history_tab.py`, `Alt+6`) is the
  third guarded surface: the bounded raw/aggregate read, the trend and *Export
  values…* stay read-only and always available, while the one **Write history…**
  send (a `HistoryUpdate` insert/replace/delete on the same node) sits behind the
  same master enable — while it is off the button is disabled, a banner names the
  setting, a programmatic call to `_on_history_write` still refuses and records a
  `guarded-operation`/`skipped` audit row, and the settings dialog unlocks the page
  live through `HistoryTab.refresh_master_enable`. Each update previews through
  `history_update_preview`, confirms with `operator_text.history_update_confirmation`,
  sends one `write_history` request (never retried) and reads the range back as
  evidence, not proof. The **Tests** page (`gui/tabs/tests_tab.py`, `Alt+8`) is the
  fourth guarded surface: the bounded read-only check suite (discovery, browsing,
  reads, subscriptions, latency, opt-in recovery) always stays available, while the
  optional **Guarded write && method call** box — the `write.*` / `method.*` checks
  for operator-configured targets — sits behind the same master enable. While it is
  off the whole box is disabled, a banner names the setting, a programmatic
  `_on_run` with targets still refuses and records a `guarded-operation`/`skipped`
  audit row, and the settings dialog unlocks the page live through
  `TestsTab.refresh_master_enable`. A ticked guarded run confirms through
  `operator_text.guarded_operation_confirmation` (via the stubbable module-level
  `ask_confirmation`), sends each listed target once through the single
  `write_service` path, and a configured-but-unticked run reports its targets as
  *skipped*, never performed; `allow_writes` is never persisted in a project.
  Phase 4
  is complete: `recording/` (pure, no asyncua/Qt/asyncio) owns the SQLite WAL
  storage core — `schema.py` (9 tables incl. the batch durability witness +
  versioned `meta` identity), `records.py` (row dataclasses + `redact_row`),
  `store.py` (`RecordingStore`: one writer thread, bounded queue, drop-newest
  backpressure with persisted gap evidence, `committed + dropped == offered`),
  `query.py` (`RecordingCatalog`, the only reader), `export.py` (streamed
  JSON/CSV with a coverage block), `retention.py` (manual by default),
  `replay.py` (`ReplayController`, pull-based and clock-free) and `tap.py`
  (`RecordingTap`, tees notifications on the asyncio thread). The session's
  **Recording** page (beyond `Alt+9`) and the window's **Recordings** library
  (`gui/tabs/recordings_tab.py`, owns no client) sit behind the
  `recording.start`/`stop`/`open` commands; the composition root builds each
  session's store. The format is documented in `docs/recording-format.md`;
  `scripts/benchmark_recording.py` is the operator-run paced-arrival benchmark
  and `tests/unit/test_recording_throughput.py` guards conservation and a
  sustained-writer-rate floor (an order-of-magnitude guard at 5 % of the 80k
  rows/s design target, operator-approved; the writers are GIL/CPU-bound — the
  development host measures 15.6–18.7k rows/s idle and 7.6–9.2k under load
  across four GIL-bound writers).
  No lossless, power-loss, encryption or historian claim is
  made anywhere. Phase 5 is complete: the guarded protocol modules
  (`node_management`, `file_transfer`, `sequence_runner`), the guarded
  `client_service` façade, the four guarded GUI surfaces (Write & call, Sequences,
  History update, Tests guarded checks) plus the Events guarded condition buttons,
  and the four guarded headless CLIs (`opcua-wb-write`/`nodes`/`file`/`sequence`)
  are implemented and tested; every send sits behind the master enable **and** its
  own confirmation, is sent once, and reports read-back as evidence. Phase 6 has
  its CI and bundle infrastructure in place (`.github/workflows/ci.yml`,
  `package.yml`, `release.yml`, the `install-qt-runtime`/`build-bundles` actions
  and the three `packaging/*.spec` bundles); the remaining Phase 6 work is the
  operator's manual native-platform checks (docking, rendering, certificate,
  recording, shutdown) and the tagged release itself per `PROMPT.md`.

## Commands (verified)

```bash
python3 scripts/validate_customizations.py    # customization validation
uv sync                                       # create .venv + dev group
uv lock                                       # refresh uv.lock
uv run pytest                                 # full suite (offscreen Qt, demo servers)
uv run pytest tests/unit -q                   # fast network-free/Qt-free subset
uv run ruff check src tests scripts           # lint gate
uv run mypy                                   # typing gate for the pure modules
uv run opcua-workbench                        # launch the GUI
uv run opcua-wb-demo-server                   # local demo server on a free port
uv run python scripts/benchmark_recording.py  # operator-run recording benchmark
uv run opcua-wb-export --help                 # headless NodeSet2/JSON/CSV export
uv run opcua-wb-compare --help                # headless comparison of two servers
uv run opcua-wb-read --help                   # headless attribute read
uv run opcua-wb-monitor --help                # headless live data-change monitor
uv run opcua-wb-events --help                 # headless live/stored events, guarded condition calls
uv run opcua-wb-conditions --help             # headless alarm summary (read-only)
uv run opcua-wb-history --help                # headless history read + confirmed HistoryUpdate
uv run opcua-wb-status --help                 # headless ServerStatus/diagnostics read
uv run opcua-wb-check --help                  # headless functional checks + guarded write/call
uv run opcua-wb-write --help                  # headless guarded single write (Qt-free, needs --confirm)
uv run opcua-wb-nodes --help                  # headless single-node create/delete/attribute write (needs --confirm)
uv run opcua-wb-file --help                   # headless device file read / confirmed write (Qt-free)
uv run opcua-wb-sequence --help               # headless run of a sequence document (Qt-free)
uv run python scripts/generate_example_nodeset.py  # regenerate examples/demo-nodeset2.xml
uv run --with pyinstaller==6.22.3 pyinstaller --noconfirm --clean --distpath dist/pyinstaller --workpath build/pyinstaller packaging/opcua-wb-export.spec   # build one bundle locally (repeat per spec)
```

- `tests/conftest.py` redirects `XDG_CONFIG_HOME`/`APPDATA` to a temp dir and
  `tests/integration/conftest.py` sets `QT_QPA_PLATFORM=offscreen`. Do not write to
  the real profile in tests. The GUI integration tests start the demo server as a
  **subprocess** (`tests/integration/gui_support.py`) because the runner owns its own
  asyncio loop; the in-process `demo_model` fixture belongs to service-level tests.
- CI (`.github/workflows/ci.yml`) mirrors the Explorer: ruff + mypy + customization
  validation + CLI registration in one job, the unit suite on a Python 3.11–3.13
  matrix, the full suite on Linux with the Qt runtime libs installed
  (`.github/actions/install-qt-runtime`), and the unit suite on Windows. The unit
  matrix needs no system Qt: its only PySide6 touch
  (`tests/unit/test_cli_registration.py`) skips itself when the libraries are
  missing. `package.yml`/`release.yml` build the PyInstaller bundles on
  `ubuntu-22.04` (glibc 2.35 floor) + `windows-latest` via
  `.github/actions/build-bundles` and smoke-test them; `release.yml` attaches the
  zips to a `v*` tag after a version guard against `pyproject.toml`.
- **Bundles** are built by PyInstaller (pinned `6.22.3` through
  `uv run --with pyinstaller==6.22.3`, so `uv.lock` stays untouched) from the three
  `packaging/*.spec` files: the windowed GUI plus the Qt-free `opcua-wb-export` and
  `opcua-wb-compare` console bundles (measured 225 MB / 68 MB / 68 MB on Linux).
  Each spec collects `asyncua` wholesale and embeds the distribution metadata (a
  frozen build must not report `0.0.0+unknown`). The demo server and the guarded
  CLIs are deliberately **not** bundled — see `packaging/README.md`. PyInstaller
  cannot cross-compile; build Linux bundles on Linux and Windows bundles on Windows.

## Architecture constraints — do not break

- **Layering.** `models/`, `config.py`, `defaults.py`, `project.py`, `formatting.py`,
  `operator_text.py`, `errors.py`, `logging_setup.py`, `exporters/`, `compare.py`,
  `reporting.py`, `trend.py`, `layouts.py`, `settings_registry.py`, `shortcuts.py`,
  `sequence_document.py` and `recording/`
  (storage core) import neither `asyncua` nor Qt. `tests/unit/test_layer_boundaries.py`
  enforces this in subprocesses; extend its module list when adding a pure module.
- **One composition root.** `session.py` is the only place that constructs transports,
  services or the per-session object graph. The GUI and the CLIs must not rebuild that
  wiring. `tests/unit/test_layer_boundaries.py` additionally forbids any `OpcUaService(...)`
  call under `gui/`: `MainWindow.add_session()` gets each new session's service from
  `open_session_context()`, and the window releases **every** session in
  `window.services` (see `gui/app.py` and `tests/integration/gui_support.py`).
- **One session mediator.** `gui/session_workspace.py` (`SessionWorkspace`) owns exactly
  one session's pages, connection state and Qt wiring; `gui/main_window.py` is a shell
  (activity bar, editor grid, window pages, docks, menus) and reaches a session only through
  `window.workspace` / `window.workspaces`. The single-session compatibility properties on
  the shell delegate to `workspaces[0]` — do not add new state to the shell; extend the
  workspace. Building a workspace or a session performs **no device activity**.
- **One grid path.** `gui/editor_grid.py` (`EditorGridController`) is the only
  arrangement of session editors: the window adds/removes/shows editors through it
  and never reparents a workspace itself. The grid owns **arrangement only** — it
  never connects, disconnects, subscribes or shuts anything down; closing a tab
  emits `editor_close_requested` and the window routes it to `close_session`.
  `current_editor_changed` is how the shell follows the active editor (Inspector,
  status bar, page buttons). Pane state in a named layout is captured/applied
  through `capture_panes`/`apply_panes` only (the grid never calls Qt's state
  API; the docks keep their own single path in `DockRegistry`). Which session
  sits in which pane is never persisted.
- **One client factory.** Only `opcua/session_setup.py` constructs an `asyncua.Client`;
  one instance per session. Session-less lookups (GetEndpoints, FindServers) use a
  short-lived channel inside that module and close it again.
- **One async bridge.** Only `gui/async_runner.py` bridges asyncio and Qt. Widgets never
  `await`; all OPC UA work runs on the single worker loop and results arrive as plain
  dataclasses through queued signals. Blocking file work goes through `submit_call()`.
- **One write path.** Only `opcua/write_service.py` parses and sends values, method
  calls and metadata writes; every sender requires a keyword-only `authorization`
  (no default). Node management lives only in `opcua/node_management.py`; FileType
  transfers only in `opcua/file_transfer.py`; HistoryUpdate only in
  `opcua/history_service.py`. Architecture tests forbid alternate paths.
- **One recording writer.** `recording/` owns the SQLite WAL database: one writer
  thread, transactional batches, bounded drop-newest backpressure with persisted gap
  evidence. Replay and offline analysis never construct a client and never contact a
  server. Retention is manual by default; age/size limits are opt-in.
- **Layout is machine-local, projects are portable.** Dock/grid layout state and
  settings persist per machine and are never written into a project file. Loading a
  project or replaying a recording causes **no device activity** — no connect, no
  subscribe, no send. Hiding a panel never connects, disconnects, subscribes or stops
  recording.
- **One layout path.** `layouts.py` (pure) owns the versioned named-layouts document
  (`format`/`version`, corrupt → default + explicit `problems`, newer refused, bounded
  set, stale panel entries pruned); `gui/dock_registry.py` (`DockRegistry`) is the
  **only** place that calls `saveState`/`restoreState`/`saveGeometry`/`restoreGeometry`.
  Panels register there by stable id (Inspector, Log); the View → Layouts menu, the
  factory `Default` seed and `AppSettings.active_layout` all go through that pair.
  Applying a layout is a display decision only — it never touches a session — and it
  reports the panels it restored and the panels it skipped
  (`operator_text.layout_applied_text`); a recovered layouts file says so
  (`operator_text.layout_recovery_text`).
- **One command path.** `shortcuts.py` (pure) owns the command registry: every menu
  action, the command palette (`gui/command_palette.py`, `Ctrl+Shift+P`) and the
  shortcut-conflict report read the same `CommandRegistry` (`standard_registry()`);
  the window binds each id to its handler as the menus build, and a widget never
  invents a key binding or calls a window method the palette cannot reach.
  `conflicts()` **reports** two commands sharing a chord and never rebinds or drops
  one. **One settings contract.** `settings_registry.py` (pure) describes every
  persisted `AppSettings` field once (key/type/default/Basic-Advanced); the
  searchable editor (`gui/settings_dialog.py`) renders that registry and never
  invents a key — `tests/unit/test_settings_registry.py` fails on drift. Managed
  keys (`recent_endpoints`, `profiles`) stay read-only rows there; a rejected value
  names itself and nothing is written.
- **One table path.** `gui/models_table.py` owns the table layer: every data
  table is a `ModelTable` (a read-only `QTableView`) over one bounded `RowModel`
  of plain `Cell` records — no `QTableWidget`/`QTableWidgetItem` in a page.
  A log's **Keep rows** bound lives in the model (`max_rows`), evicts the oldest
  rows, and its `dropped` counter is named in the page's status line; a dropped
  row is never silent. Monospace columns are a model role (`mono_columns`), not
  per-item fonts. Repaints that follow notifications go through
  `CoalescedRepaint`, never a per-notification repaint. The inspection **tree**
  stays a `QTreeWidget` (lazy loading belongs there). The compatibility surface
  (`item(r, c)` → `CellHandle`, `itemSelectionChanged`, `setRowCount`,
  `setRangeSelected`, `currentRow`) exists for call sites and tests — new fill
  code uses the model API (`row_model`), not the shim.
- **One project path.** `project.py` (pure) owns the versioned project document
  (`format`/`version`, secret-free by construction, newer refused, unknown keys
  filtered); `MainWindow.project_state`/`save_project`/`open_project` are the
  only window entry points and `SessionWorkspace.project_state`/
  `apply_project_state` the only per-session ones. The File menu and the palette
  go through the same `project.open`/`project.save` commands. Blocking file work
  runs on the runner's executor (`submit_call`), never in a widget slot. Loading
  a project causes **no device activity**: it fills widgets and returns.
  A page that contributes project state exposes one `*_state()` getter and one
  `apply_*_state()` setter — never a second copy of the fields in the window.
- **One focus path.** `gui/focus.py` (`FocusMemory`) is the only widget-focus
  memory: `SessionWorkspace` notes the focused widget before every page switch
  and restores it (or the page's declared first focusable) after; the window
  does the same for its own pages and re-applies it after a layout restore.
  Focus memory is display-only — it never connects, subscribes or sends, a
  deleted widget is dropped (never touched), and shutdown clears it. Keyboard
  routes come from the command registry only: `F6` (`view.focus.cycle`) walks
  bar → editors → visible docks (a hidden dock is skipped), `Alt+1..9`
  (`page_jump_specs`) jump to the first nine pages (Export and Recording sit
  beyond Alt+9),
  and the shipped keymap
  must stay conflict-free — `conflicts()` is a test assertion, never a warning
  to ignore. No widget may install a competing shortcut, and the single
  Ctrl+C copy binding stays `WidgetWithChildrenShortcut`.
- **A narrow pane never clips.** A dense horizontal control row (label + field
  + buttons) is a `gui/flow_layout.py::FlowLayout`, not a `QHBoxLayout`, so it
  wraps to a new line when a pane is narrowed by a resize or an editor split
  instead of truncating a label or button; a stretched field still fills its
  line. A single-line status/header label is a `gui/elided_label.py::ElidedLabel`,
  which keeps the full text in `text()` and the tooltip and paints an elided
  copy when too narrow — never a plain `QLabel` that clips mid-word. These are
  display-only (no device activity). `scripts/probe_layout.py` measures the
  symptom offscreen at several window sizes; a new dense row or status label
  that clips is a regression (the clipped-text count must stay 0).
- **Accessible names are part of the widget.** Every glyph-only activity
  button, dock, chip, status/error label and `ModelTable` carries a
  non-empty `accessibleName` that describes the widget (a bar button's name
  equals its tooltip; a table's name is derived from its headers). Names
  never carry an invented protocol fact, and a page status label without an
  explicit name is named centrally in `TabRuntime._set_status`.
- **A dropped link is never a connected chip.** `ConnectionPage` polls
  `service.connection_state()` only while connected; with the reconnect
  supervisor enabled (the setting the *connect* used, not the current checkbox)
  every non-connected state means "still trying" and the chip says
  *Link lost · reconnecting…* plus `reconnect_started`; without it the loss is
  final, is reported once via `connection_lost`, and the chip says
  *Link lost (state)*. Never mark a retried link disconnected, never claim a
  session the client is still retrying, and never retry a send on the operator's
  behalf.
- **Honesty rules.** A timeout is `outcome_unknown`, never "failed" or "absent". An
  acknowledgement is never proof of persistence. Partial, inaccessible or differently
  scoped data is warned about explicitly. Safety-relevant operator text lives in
  `operator_text.py`, not in widgets.
- **Credentials are memory-only.** Passwords and private-key passwords are never
  persisted, never logged (the redaction filter is eager), and refused by the project
  document's `assert_no_secrets` check.
- Verified protocol facts live only in `docs/api-verification.md` (asyncua APIs) and the
  constants modules. Never invent an asyncua API or a wire constant — verify it against
  the installed package first and record it.

## Agent workflow

- Roles and their tool restrictions live in `.github/agents/`; scoped rules live in
  `.github/instructions/`; reusable procedures live in `.github/skills/`. The manual
  workflow is **Planner → Implementation/Specialist → Tests → Review → Release**
  (see `docs/agent-workflow.md`).
- After touching any customization file, run `python3 scripts/validate_customizations.py`
  and keep it clean (exit 0). Do not loosen the validator to silence a finding; fix the
  file, or add a deliberate entry to `scripts/customization_allowlist.json` with a reason.

## Conventions

- Public behaviour changes require updating, in the same change: `README.md`,
  `PROMPT.md` status, `CHANGELOG.md`, and the relevant `tests/`.
- Test case IDs use a functional namespace (`env.*`, `parser.*`, `protocol.*`,
  `write.*`) and are displayed verbatim. Never introduce delivery-phase numbering in
  an ID.
- Operator-visible text (window title, badges, report headers) carries the version and
  capability, not a phase number.
- New versioned documents carry `format` + `version` keys; unknown newer versions are
  refused with a "written by a newer build" error; loaders filter unknown keys.

## Pitfalls

- Do not commit, tag, push or release without explicit operator authorization; check
  `git status` first and make backups before bulk edits.
- The sibling folder `ms-opcua_exds-pyapp` holds an abandoned duplicate of the product
  brief. Do not edit it; this folder is the workbench target.
- Windows-only code paths (certificate stores, Qt platform integration) cannot be
  executed on this Linux host; only monkeypatched unit tests cover them.
- `uv run pytest` can fail with "Failed to spawn" when `.venv/bin/` scripts keep a
  foreign shebang after the folder was moved; fix with `uv sync --reinstall`.
- The customization validator uses a deliberately simple frontmatter parser: keep
  frontmatter values flat (no nested maps, no `hooks:`), quote descriptions containing
  colons, and keep skill `name` equal to the folder name.
