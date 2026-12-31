# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); the version is read from
the installed distribution metadata (`pyproject.toml` is the only place to bump it).

## [0.1.0] - Phases 1–6 (in progress)

### Added
- Product contract (`PROMPT.md`), working rules (`AGENTS.md`) and the agent
  workflow (`.github/` customizations, `docs/agent-workflow.md`) with a
  self-checking validator (`scripts/validate_customizations.py`).
- Pure domain layer: `models/` package, `config.py` (settings + trust store),
  `defaults.py`, `project.py`, `errors.py`, `logging_setup.py` (secret redaction,
  `LogBus`), `formatting.py`.
- Protocol layer over `asyncua==2.1.0`: `opcua/session_setup.py` (the only client
  factory), `browse.py` (session-level browse with continuation points),
  `attributes.py`, `node_reader.py`, `node_ids.py`, `security.py` (endpoint
  selection without silent downgrade), `ua_names.py`, `serialize.py`,
  `value_read.py`, `engineering.py`, `path_support.py`, `certificate_chain.py`,
  and the `OpcUaService` façade.
- Composition root `session.py` (`build_service` / `open_session_context`).
- Demo server (`demo/demo_server.py`, `opcua-wb-demo-server`).
- GUI shell (`opcua-workbench`): activity bar, Connection and Address-space pages,
  Inspector and Log docks, light/dark/system themes persisted in settings,
  ordered shutdown.
- Verified asyncua API record: `docs/api-verification.md` (sections are added as
  the features that need them land).

### Added — Phase 2 (read-only engineering workflows)
- Read-only engineering services over the same client: `traversal.py` (bounded
  address-space downloads with node/batch/time budgets and coverage evidence),
  `nodeset2.py` + `nodeset2_validation.py` (dependency collection and export),
  `exporters/` (JSON/CSV/NodeSet2 writers, the JSON/NodeSet2 loaders, and the
  observation/history/status log documents), `compare.py` (namespace-URI +
  identifier identity, a separate `not_comparable` bucket),
  `server_diagnostics.py`, `monitor_service.py` + `monitor_session.py`,
  `event_service.py` + `event_session.py`, `condition_state.py` (on-demand
  A&C state reads), `history_service.py` (raw `HistoryRead`), `trend.py`,
  `check_support.py` + `test_runner.py` (read-only functional checks) and
  `reporting.py` (JSON/HTML reports).
- Nine GUI pages wired through `main_window.py`: Connection, Server, Address
  space (the graph-aware `browser_tab.py` inspection tree), Live monitor, Events,
  History, Tests, Compare and Export, with the shared `TabNotice` / `OptionsRow`
  / `SelectionMarker` / `table_clipboard` conventions.
- Qt-free headless CLIs over the same services: `opcua-wb-export`,
  `opcua-wb-compare`, `opcua-wb-read`, `opcua-wb-monitor`, `opcua-wb-events`,
  `opcua-wb-conditions`, `opcua-wb-history`, `opcua-wb-status` and
  `opcua-wb-check`.
- The Events page exposes only the **unguarded** ConditionRefresh; guarded
  writes, method calls, node management, FileType transfers, sequences and the
  guarded CLIs arrive with Phase 5. `history_service`'s HistoryUpdate and
  `write_service`'s send paths are implemented and unit-tested but dormant
  (no reachable caller until Phase 5).
- Lifted GUI integration suite (offscreen GUI tests, demo-server subprocesses) and the
  PySide6 stability reproducer (`tests/integration/test_pyside_stability.py`).

### Added — Phase 3, Increment 1 (multi-session shell)
- `gui/session_workspace.py`: `SessionWorkspace` owns exactly one session's eight
  pages (Connection, Server, Address space, Live monitor, Events, History, Tests,
  Export), its connection state and its Qt wiring. Sessions never share a client,
  namespace table, address space or live-monitor subscription — including two
  sessions to the same server. Building a workspace performs no device activity.
- `gui/main_window.py` is now a shell: an 11-button activity bar over a session
  stack plus the window-level pages **All monitors** (`gui/tabs/unified_monitor_tab.py`,
  a merged read-only view of every session's monitor), **Compare** and
  **Logs & reports** (`gui/tabs/logs_tab.py`). `add_session()` takes each new
  session's service from the composition root; the window releases every session
  in `window.services` on shutdown.
- The Inspector dock follows the active session (`InspectorDock.set_service`); a
  background session's selection never moves it.
- View menu: next/previous page (`Ctrl+PgDown`/`Ctrl+PgUp`), next/previous session
  (`Ctrl+Tab`/`Ctrl+Shift+Tab`, window-level pages skipped), and one switch that
  expands every page description in every session and window page.
- Architecture tests: no `OpcUaService(...)` call anywhere under `gui/`; the
  HistoryUpdate owner, the read-only condition-state reader and the
  keyword-only `authorization` on every sender are now guarded.
- New integration tests (`tests/integration/test_gui_sessions.py`) for session
  independence, close-last-reopens-one, in-flight browse cancellation, unified
  monitor registration, keyboard navigation and the Inspector hand-off; the
  layout suite gained the description-switch and target-marker rules.

### Added — Phase 3, Increment 2 (named layouts + dock registry)
- `layouts.py` (pure: no Qt, no asyncua): the versioned named-layouts document
  (`format`/`version`, atomic writes, unknown keys filtered). A corrupt file
  yields the default document plus an explicit `problems` note; a document
  written by a newer build is refused; an unusable or oversized state blob is
  dropped and named, never half-applied. The saved set is bounded
  (`MAX_NAMED_LAYOUTS`) and an eviction is reported, never silent. Layouts are
  machine-local (`layouts.json` next to `settings.json`) and never part of a
  project file.
- `gui/dock_registry.py`: `DockSpec`/`DockRegistry` — the only place that calls
  `saveState`/`restoreState`/`saveGeometry`/`restoreGeometry`. Panels register
  by stable id (Inspector, Log); a capture is one layout record, applying a
  layout reports the panels the window does not have instead of faking them,
  and stale panel entries are pruned on startup.
- The View menu gained a **Layouts** submenu: apply, **Save current layout…**
  and **Remove**, plus **Reset to default layout**. The factory arrangement is
  seeded once as the `Default` layout, so Reset is a real layout, not a special
  case. The active layout name persists in `AppSettings.active_layout`.
- Recovery is honest: a corrupt or newer layouts file falls back to the
  default arrangement and the status bar says so via
  `operator_text.layout_recovery_text`; applying a layout reports what it
  restored and which panels it skipped via `operator_text.layout_applied_text`.
- Tests: `tests/unit/test_layouts.py` (round-trip, version refusal, entry
  repair, bounds, pruning, secret check) and
  `tests/integration/test_gui_layouts.py` (registry capture/apply, a saved
  layout surviving a second window, corrupt/newer-file recovery, stale-panel
  pruning, and the honesty contract: applying a layout or hiding a panel never
  touches a connected session). `layouts` joined the pure-module boundary list
  and the mypy gate.

### Added — Phase 3, Increment 3 (editor grid)
- `gui/editor_grid.py`: `EditorGroup` (a closable, movable tab bar over a stack
  of session editors) and `EditorGridController` (a `QSplitter` of such panes).
  The grid owns **arrangement only**: closing a tab emits a request and the
  window routes it to `close_session`; moving an editor between panes reparents
  the widget and never touches its service. Commands: **Split editor right**
  (`Ctrl+\`, refused when the pane holds one editor), **Toggle split
  orientation** (`Ctrl+|`), **Focus next pane** (`Ctrl+6`) and **Close editor**
  (`Ctrl+W`). Clicking a tab or focusing a pane makes that editor the active
  session, and the Inspector, status bar and page buttons follow.
- The window's central area is now `QStackedWidget[editor grid | All monitors |
  Compare | Logs & reports]`; the old session stack is gone. Sessions are tabs
  of the active pane until split, so two sessions can sit side by side, each
  with its own pages, subscription and Inspector target.
- Named layouts now carry the pane arrangement: the layouts document is
  **version 2** (`PaneState`: orientation + relative pane sizes). Version-1
  files still load — a v1 layout simply has no pane state — and a layout saved
  with a different pane count restores the orientation and says the sizes were
  skipped (`operator_text.layout_panes_text`) instead of stretching them. Which
  session sits in which pane is deliberately never persisted.
- Tests: `tests/integration/test_gui_editor_grid.py` (one pane/one editor at
  start, tabs, split/refusal, orientation toggle, pane focus and the Inspector
  hand-off, tab-click activation, closing a tab closes only that session,
  closing the last editor reopens one, layout pane round-trip and honest
  mismatch reporting, and the acceptance test: two sessions side by side, each
  monitoring its own demo server, merged in **All monitors** with per-session
  labels — closing one drops only its rows). `tests/unit/test_layouts.py`
  gained the version-2 pane round-trip, v1 migration, floor refusal and repair
  cases.

### Added — Phase 3, Increment 4 (command registry, palette, settings editor)
- `shortcuts.py` (pure, Qt-free): the command registry. `CommandSpec`/`Command`/
  `CommandRegistry` with stable ids, categories, normalized chords
  (`normalize_key` makes `Ctrl+Shift+Tab` and `shift+CTRL+tab` compare equal),
  enable/checked state, `find()` (every word must match id/title/category/
  description/shortcut) and `conflicts()` — which **reports** two commands
  sharing a chord and never rebinds or drops one. `STANDARD_COMMANDS` is the
  shipped keymap (20 commands: sessions, pages, editor panes, layouts,
  appearance, palette, settings, about, exit); `standard_registry()` returns it
  unbound and the window binds each id to its handler as the menus build.
- `gui/command_palette.py`: the searchable palette (`Ctrl+Shift+P`). A thin view
  over the registry — it filters with `find()`, shows each command's category
  and native shortcut, and triggers through the registry; it never calls a
  window method directly and never defines a binding of its own. Enter runs the
  highlighted command, Up/Down move the selection while the caret stays in the
  search box, Esc closes. Opening it performs no device activity.
- `settings_registry.py` (pure): every persisted `AppSettings` field described
  once — key, title, description, kind, default, Basic/Advanced category,
  choices/bounds, restart-required and an optional validator
  (`validate_endpoint` for the endpoint URL). `recent_endpoints` and `profiles`
  are **managed**: read-only rows that name their owner, never an editable
  field. `validate()`/`coerce_text()` are the one rule set the editor uses.
- `gui/settings_dialog.py`: the searchable settings editor. One row per
  registry entry, grouped Basic/Advanced, each with its validated editor and
  description; a rejected value names itself in the row and the status line and
  **nothing is written** (no partial apply). Apply diffs against the settings,
  saves only when something changed, and emits the changed keys so the window
  re-applies the theme and page descriptions; `log_level` says it takes effect
  on the next start.
- The window now builds every menu action from the registry (`_command_action`
  keeps the pinned action attributes and shortcuts), reports any shortcut
  conflict at startup through the log and status bar without fixing it, and
  gained **Command palette…** and **Settings…** in the View menu.
- Tests: `tests/unit/test_shortcuts.py` (normalization, the shipped keymap is
  conflict-free, bind/trigger gating, conflict reporting without rewriting,
  `find()` word rules, toggle semantics), `tests/unit/test_settings_registry.py`
  (the drift tests: registry keys == `AppSettings` fields, declared defaults ==
  dataclass defaults; per-kind validation and coercion), and
  `tests/integration/test_gui_palette_settings.py` (every command bound after
  the menus build, palette filtering/triggering through the registry, enabled
  gating, switch commands, a conflict reported not rewritten, the dialog
  rendering every key, managed rows read-only, theme apply persists and
  re-appears in the Appearance menu, an invalid endpoint refuses and writes
  nothing, no-change says so, filtering, and both windows touch no device).

### Added — Phase 3, Increment 5 (model/view tables, coalesced repaints)
- `gui/models_table.py`: the shared table layer every high-volume view now uses.
  `RowModel` (a `QAbstractTableModel` of plain `Cell` records) is **bounded**: a
  `max_rows` bound evicts the oldest rows first and counts every eviction in
  `dropped`, which the page names in its status line — a dropped row is never
  silent. `overflow="drop-newest"` refuses incoming rows instead, for views
  where history matters more than the latest value. `ModelTable` is the
  read-only `QTableView` the pages embed: monospace columns are a model role
  instead of per-item font churn, and a small `QTableWidget`-shaped surface
  (`item(r, c)` returning a read/write `CellHandle`, `itemSelectionChanged`,
  `setRowCount`, `selectRow`, `setRangeSelected`, `currentRow`) keeps existing
  page code and tests working while the fill paths move onto the model.
  `CoalescedRepaint` merges repaint requests into one callback per interval, so
  paint cost follows the screen and not the notification rate.
- Converted every data table to the model/view path: the Live monitor's
  monitored-item list and notification log, the merged **All monitors** tables,
  the Events sources/log/alarm-summary tables, the History values table, the
  Server status and monitored-item tables, the Tests results table, the
  Compare differences table, the Connection endpoint table, the Inspector
  attribute table, and the browser's Attributes and References tables. The
  notification logs now enforce their **Keep rows** bound inside the model
  (one eviction path, one counter) and report `N dropped by the Keep-rows
  bound` next to the existing pause counter.
- The Live monitor's trend redraw now runs through `CoalescedRepaint`
  (250 ms) instead of a hand-rolled single-shot timer; the copy path
  (`gui/table_clipboard.py`) already read through the model and works on the
  new views unchanged. The browser's inspection **tree** stays a `QTreeWidget`
  (lazy loading belongs there); only its tables were converted.
- Both theme stylesheets gained `QTableView` selectors so the converted tables
  keep the same border, alternating rows, gridlines and item padding.
- Tests: `tests/integration/test_models_table.py` (bound eviction + dropped
  counter, drop-newest refusal, shrink-now, clear resets the counter,
  gap-safe `remove_rows`, resize grow/truncate, `set_cell` payload +
  `dataChanged`, read-only flags, the compat surface including the
  `itemSelectionChanged` mirror, and coalescing: twenty requests → one
  repaint, `flush`, `stop`). The existing GUI assertions keep passing through
  the shim — no test was rewritten to a new API.

### Added — Phase 3, Increment 6 (connection state surface + projects)
- The Connection page is the session's honest status surface. A `status_chip`
  alias, an inline `error_label` that names a refused connect or discovery
  instead of hiding it in the status bar, and a **recent-endpoint picker**
  (`AppSettings.recent_endpoints`, newest first, bounded): selecting an entry
  only fills the URL field — it never discovers, connects or sends.
- **Automatic reconnect** is an explicit choice: a Resilience group with an
  `auto_reconnect` checkbox persisted in settings, and a connection-state
  observer that polls the client only while connected. With the supervisor
  enabled (the setting the *connect* used, not the current checkbox), every
  non-connected state means *still trying*: the chip reads
  `Link lost · reconnecting…` and `reconnect_started` fires once — a dropped
  link is never shown as connected, and a retried link is never marked
  disconnected. Without it the loss is final, reported once through
  `connection_lost`, and the chip reads `Link lost (state)`. A restored link
  says so (`connection_restored`).
- `apply_profile` / `connection_profile` round-trip the editor through a
  secret-free `ConnectionProfile`: a password is never restored, and applying
  a profile fills widgets and says *Nothing has been sent*.
- **File-menu projects**: `project.open` (Ctrl+O) and `project.save` (Ctrl+S)
  in the command registry, the File menu and the palette. `MainWindow.project_state` /
  `save_project` / `open_project` and `SessionWorkspace.project_state` /
  `apply_project_state` are the only entry points; blocking file work runs on
  the runner's executor (`submit_call`), never in a widget slot. Saving
  captures every open session (connection profile, start node, active page,
  export/monitor/tests configuration); loading replaces the sessions,
  restores their editors, and **connects, subscribes and sends nothing** —
  the report says so explicitly. A monitor list restored from a project is
  pending rows, never a subscription.
- Tests: `tests/integration/test_gui_connection_states.py` (idle error label,
  a refused connect names itself, the recent picker fills only the URL, the
  checkbox persists and the *connect-time* setting decides a loss, supervisor
  loss → reconnecting chip + one `reconnect_started`, final loss → one
  `connection_lost`, profile round-trip is secret-free) and
  `tests/integration/test_gui_project.py` (save writes the document without
  touching a server and captures every session, loading restores editors and
  connects nothing, a broken or newer document is refused and keeps the
  sessions, a smuggled password is refused before use and never echoed, a
  cancelled dialog changes nothing, the File-menu actions come from the
  registry, and a secure profile round-trips through the document).

### Added — Phase 3, Increment 7 (keyboard navigation, focus memory, accessibility)
- **Focus memory** (`gui/focus.py`): `FocusMemory` remembers the last focused
  widget per page and restores it when the page is shown again — returning to
  a page returns the caret to where the operator left it, and a first visit
  lands on the page's declared first focusable control. A deleted widget is
  dropped honestly (never touched), a focus-less switch keeps the previous
  memory, and `SessionWorkspace` / `MainWindow` route every page switch,
  editor activation and layout restore through it. Shutdown clears the memory.
- **Keyboard navigation**: `F6` (`view.focus.cycle`) walks the keyboard
  between the activity bar, the editor grid and the visible docks — a hidden
  dock is skipped, never landed on, and each hop names the area it landed in
  through the status line. `Alt+1`…`Alt+9` (`view.page.jump.<id>`, generated
  by `shortcuts.page_jump_specs`) jump to the first nine pages; the titles
  name the page ("Go to page 3: Live monitor"), the View menu's page rows
  carry the same chords, and the palette finds each jump by page name. The
  last pages stay reachable through the bar, the menu and `Ctrl+PgUp/PgDn`.
  The shipped keymap — page jumps included — reports **no conflicts**.
- **Accessible names**: the activity bar and every glyph-only button carry an
  `accessibleName` equal to the page name (never the glyph), the docks read
  `Inspector` / `Log`, the status bar's message and session labels, the
  connection chip / status / error labels and every `ModelTable` (header-derived,
  e.g. `Table: Policy, Mode, Tokens, URL`, mirrored on the header) are named;
  a page status label without an explicit name is named centrally in
  `TabRuntime._set_status`. Names describe the widget, never an invented
  protocol fact.
- **Multi-monitor honesty**: the window restores into the available geometry of
  the screen matching its saved position, and when that screen is gone the
  window is clamped back into a live screen instead of opening off-desktop
  (`showEvent` → `_clamp_into_available_geometry`); the 900×600 minimum and
  the initial-size clamp are unchanged.
- Tests: `tests/integration/test_gui_navigation.py` (conflict-free shipped
  keymap with and without a window, `Alt+1..9` stop at nine and match the
  View-menu rows, a jump shows its page and an unknown id is refused, F6
  cycles `grid → inspector → log → bar` and skips a hidden dock, every
  registered command has a live handler and the palette finds its jumps) and
  `tests/integration/test_gui_accessibility.py` (focus memory restores a
  non-first widget across a page round-trip and falls back on a first visit,
  every activity button/dock/chip/label/table carries a non-empty accessible
  name, a window parked on a vanished monitor is moved back and a window on a
  live screen is left alone).

### Added — Phase 4, Increment 1 (recording storage core)
- Pure SQLite storage layer (`recording/`): imports neither `asyncua`, Qt nor
  asyncio, so it can never contact a device (architecture-enforced).
  `models/recording.py` owns the vocabulary — `RECORDING_FORMAT`
  (`opcua-workbench-recording`), `SegmentState`, `CloseReason`, `GapKind`,
  `AUDIT_KINDS`.
- `recording/schema.py`: nine tables — `meta` (format/version identity),
  `segment`, `stream`, `value_sample`, `event_record`, `connection_record`,
  `audit_record`, `gap_record` and the **batch durability witness** — with
  writer PRAGMAs (`WAL`, `synchronous=NORMAL`) and a read-only reader set.
- `recording/records.py`: five row dataclasses (value/event/connection/audit/
  gap) that know their own table, columns and values; `SegmentInfo` and
  `RecordingStatus`.
- `recording/store.py`: `RecordingStore` — one file, one writer thread, one
  bounded queue. `submit()` never blocks and never raises: a full queue drops
  the **newest** row, counts it, and persists the loss as gap evidence, so
  `committed + dropped == offered` always holds. `start()`/`close()` are the
  only lifecycle; a close timeout leaves an honest `partial` segment.

### Added — Phase 4, Increment 2 (durability and failure honesty)
- `tests/support_recording.py`: the subprocess driver and
  `verify_recording_file()` — the read-only witness proof (every row carries
  its batch, every witness's `counts_json` matches the rows it committed,
  stream counts match reality, a closed segment has a stop time).
- `tests/integration/test_recording_durability.py`: a SIGKILL after committed
  batches keeps the witness consistent and the killed segment never reads as
  closed; kills at three moments mid-transaction never expose a partial batch;
  a clean close marks `closed`, records a stop time and checkpoints the WAL.
- The store's close-path writes use a bounded busy timeout (750 ms) so a
  writer parked inside its transaction cannot stall `close()`, and a
  close-path write that still cannot proceed names itself in
  `status().problems` instead of losing the evidence silently.

### Added — Phase 4, Increment 3 (offline query, export, retention)
- `recording/query.py`: `RecordingCatalog` is the **only** reader — a
  read-only URI connection, the document identity gate (a foreign format or a
  newer version is refused, never half-read), bounded `LIMIT`/`OFFSET` paging
  over every table with node and time-window filters, and `trend()`, which
  reuses `trend.py::build_trend_series` over stored values (no second series
  path).
- `recording/export.py`: streamed JSON/CSV export of one segment through the
  catalog only — a versioned document with a `coverage` block naming
  `rows_requested`/`rows_written`/`dropped`/`gaps`/`truncated`, written to a
  temp file and renamed, so a failed export never leaves a half-written target.
- `recording/retention.py`: manual-by-default retention. `prune(enabled=False)`
  — the shipped default — returns its report **without opening the file for
  writing**; when enabled only stopped segments are eligible, and
  `freed_bytes` are bytes the file actually gave back.
- `redact_row`: `RecordingStore.submit()` passes every free-text field through
  the shared secret redactor **before the row is queued**, so a registered
  secret never reaches the database, the WAL sidecars or an export
  (secret-sentinel test covers all five surfaces).

### Added — Phase 4, Increment 4 (offline replay)
- `recording/replay.py`: `ReplayController` is pull-based and clock-free — the
  timeline (samples + events merged by time then sequence, normalised to 0 ms)
  is materialised in the constructor, and `advance`/`step`/`seek`/`set_speed`
  are pure state transitions; the GUI owns the timer. Speed clamped to
  [0.1, 50]; a bounded timeline that had to cut says so in
  `ReplayStatus.summary_text()`.
- `tests/integration/test_recording_replay_isolation.py` poisons the socket
  routes and blocks the `asyncua` import, then replays a committed recording
  end to end: replay never constructs a client and never contacts a device.
  The UI labels it *"from the recording, not the device"*.

### Added — Phase 4, Increment 5 (capture tap, connection and audit records)
- `session.py`: the one composition root builds each session's
  `RecordingStore` (`build_recording_store`, `default_recording_path`);
  constructing a session touches no disk and performs no device activity.
- `recording/tap.py`: `RecordingTap` tees monitor/event notifications on the
  asyncio thread before they are marshalled to Qt. A non-Good subscription
  status becomes an `overflow` gap (the server said it dropped notifications);
  an unknown payload is counted, never raised; a failing GUI callback never
  loses the row and a failing store never loses the GUI callback.
- The connection page's lost/reconnect/restore signals and the test-run and
  ConditionRefresh results become `connection_record` and `audit_record` rows.
  Hiding a page never stops a recording; a closed tab flushes its recorder,
  and window shutdown flushes every recorder before the worker loop dies.

### Added — Phase 4, Increment 6 (recording pages, commands, settings)
- The session's **Recording** page (`gui/tabs/recording_tab.py`, last page,
  `Alt+9`): start/stop drive the store on the executor; the status line names
  the drop counter and the gap count; the options row names every non-default;
  a disconnect never stops a recording (deliberately not a `_session_pages`
  shutdown member).
- The window's **Recordings** library (`gui/tabs/recordings_tab.py`, owns no
  client): folder listing, open by path, segment/kind/node-filter queries,
  replay (play/pause/step/rewind/speed/seek), trend, JSON/CSV export,
  delete-segment and prune. Every SQLite read opens its own short-lived
  catalog on the executor thread.
- `recording.start` / `recording.stop` / `recording.open` join the command
  registry (menus, palette and the conflict report consume them); a Recording
  menu was added; the ripple is 9 session pages, 4 window pages, 13 activity
  buttons.
- Eight persisted settings (`recording_directory`, queue/batch/flush, the
  prune trio, `last_recording_path`) with registry specs;
  `recording_directory` is honoured end-to-end by the composition root.
  Operator sentences live in `operator_text.py`.

### Added — Phase 4, Increment 7 (format doc, benchmark, throughput guard)
- `docs/recording-format.md`: the on-disk contract — identity and refusal
  rules, the honesty contract (observation log, no lossless/power-loss/
  encryption/historian claim), PRAGMAs, every table and vocabulary, the
  secrets path, the export documents, retention, replay and the measured
  throughput story.
- `scripts/benchmark_recording.py`: the operator-run paced-arrival benchmark
  (4 stores × 200 nodes × 100 Hz). It reports offered/committed/dropped per
  store, asserts conservation, and prints the honest context (synthetic rows,
  no device; producers share the GIL with the writers as the real client does).
- `tests/unit/test_recording_throughput.py`: offers the design volume to four
  real stores and asserts conservation always, a read-back of every committed
  row from the reopened file, and a sustained-writer-rate floor — an
  order-of-magnitude guard at 5 % of target (operator-approved; the writers are
  GIL/CPU-bound so the rate scales with host load: the development host measures
  15.6–18.7k rows/s idle, 7.6–9.2k while busy). Measured over the best of
  several gated drains where only the writer threads run — a single timed
  window inside the full suite can be preempted by unrelated host work, and
  every round must still satisfy conservation and read-back.
- Writer performance, measured not guessed: the all-samples batch takes a
  fast path (one pass per row, `executemany` with a pre-built statement,
  per-distinct-node stream statements, `last_insert_rowid()` for the witness
  bounds), and `wal_autocheckpoint` is raised to 10000 after the default 1000
  was measured stalling single commits 30–47 ms. `RecordingStore.queue_depth()`
  is the new cheap in-memory introspection so a drain can be measured without
  opening a database connection.

### Added — Phase 5, Increment 1 (pure sequence-document layer)
- `sequence_document.py` (pure: no asyncua, no Qt): the single validation point
  for operator-written sequence documents (format `opcua-workbench-sequence` v1).
  A document is validated once, before anything is executed: an unknown step kind,
  a missing target, a write without a value, a non-read-only gate verify, a
  keepalive without acquire steps or a newer version is refused with a message
  naming the step. Atomic save, unknown keys filtered by the model round-trip, a
  foreign format (e.g. the sibling Explorer's) is refused.
- `examples/demo-01..03 .opcua-sequence.json`: write/read-back with tolerances,
  the four ways to address a method call, `wait_until` plus an optional `ensure`
  whose node does not exist — all against the demo server's own nodes.
- `tests/unit/test_sequence_document.py`; the module joins `_PURE_MODULES` and
  the mypy file list.

### Added — Phase 5, Increment 2 (guarded protocol modules and façade)
- `opcua/node_management.py`: the only AddNodes/DeleteNodes sender; one node per
  request, keyword-only authorization, read-back verification, no batch/retry.
- `opcua/file_transfer.py`: the only FileType transfer path; Open/Read/Write/Close
  sequences resolved by BrowseName, bounded bytes and chunks, `Close` in `finally`,
  upload read-back reported as evidence, never proof.
- `opcua/sequence_runner.py`: device-neutral runner; preconditions, gate on/verify,
  keepalive, bounded steps, gate release in `finally`, cancellation semantics,
  `outcome_unknown` for a cancelled in-flight send.
- `opcua/client_service.py`: the guarded façade (write/call/attribute previews and
  sends, node create/delete, device file read/write, HistoryUpdate preview/send,
  `condition_action`, `run_sequence`/`release_sequence_gate`); every send states
  its keyword-only authority.
- Boundary rules for AddNodes/DeleteNodes and file-transfer ownership,
  write-service transport neutrality and the Qt-free CLI front ends; new unit and
  demo-server integration tests; `docs/api-verification.md` gains the verified
  sections for node management, metadata writes, guarded write/call and FileType
  transfers.

### Added — Phase 5, Increment 3 (Write & call page, guarded-operations master enable)
- `gui/tabs/write_tab.py`: `WriteCallTab` — value, metadata attribute, node
  create/delete, method call and device-file sends, each behind its own
  confirmation; the method-args table is a `ModelTable` with a single editable
  Value column.
- The **guarded-operations master enable** (`AppSettings.guarded_operations_enabled`,
  default **off**, described once in `settings_registry.py` as "Allow guarded
  operations"). While off the send controls are disabled, a banner names the
  setting, a programmatic send handler still refuses and records a
  `guarded-operation`/`skipped` audit row, and the read-only previews keep
  working; the settings dialog unlocks the page live via `refresh_master_enable`.
- `gui/models_table.py`: declared `editable_columns` (the honest single exception
  to the read-only table). The page joins the ten session pages (`Alt+7`).

### Added — Phase 5, Increment 4 (Sequences page, project sequence state)
- `gui/tabs/sequences_tab.py`: `SequencesPage` — loads an operator-written
  `opcua-workbench-sequence` document, edits its `${name}` inputs, and runs,
  dry-runs or stops it. The inputs, document-steps and run-timeline tables are
  `ModelTable`s; a run or gate release records a `guarded-operation` audit row on
  the session recording. **Run** and **Release gate now** sit behind the master
  enable; a **Dry run** always stays available and sends nothing.
- The workspace captures/restores the document path and inputs through the
  project (`sequence_state`/`apply_sequence_state` — loading a project never runs
  one). The page joins the eleven session pages (`Alt+9`).

### Added — Phase 5, Increment 5 (Events guarded condition methods, guarded CLI calls)
- The Events page (`gui/tabs/events_tab.py`, `Alt+5`) gains the five **guarded**
  condition method buttons — Acknowledge, Confirm, Enable, Disable and AddComment
  — on the one selected event. Each is a single confirmed
  `client_service.condition_action` call of the condition's own method (resolved
  below the condition node by its standard browse name, never a NodeId the client
  invents), sent once and never retried; the comment is asked first and an empty
  AddComment is refused locally. Like the other guarded surfaces they sit behind
  the master enable: while it is off the buttons are disabled, a banner names the
  setting, a programmatic call still refuses and records a
  `guarded-operation`/`skipped` audit row, and the **unguarded** ConditionRefresh
  and on-demand condition-state reads keep working. The settings dialog unlocks
  the page live via `EventsTab.refresh_master_enable`.
- `cli_events.py` (`opcua-wb-events`) is no longer read-only-only: `--acknowledge
  EVENTID` and `--condition-action ACTION --eventid HEX --condition NODEID
  [--comment TEXT]` send one condition method call, and every one of them needs
  `--condition`, `--confirm` **and** the master enable (read from the persisted
  `AppSettings` through the `_master_enabled()` seam) — without either, nothing is
  sent and the refusal names the setting. `--refresh` stays unguarded. The
  result line is the safety-relevant `condition_action_result_text`, printed even
  with `--quiet`.

### Added — Phase 5, Increment 6 (History guarded update, guarded CLI update)
- The History page (`gui/tabs/history_tab.py`, `Alt+6`) gains the one **guarded**
  **Write history…** send: a `HistoryUpdate` that inserts, replaces or deletes
  stored values on the same node. It previews through `history_update_preview`,
  confirms with `operator_text.history_update_confirmation`, sends one
  `write_history` request (never retried) and reads the affected range back as
  evidence, not proof. Like the other guarded surfaces it sits behind the master
  enable: while it is off the button is disabled, a banner names the setting, a
  programmatic call to `_on_history_write` still refuses and records a
  `guarded-operation`/`skipped` audit row, and the bounded raw/aggregate read, the
  trend and *Export values…* keep working. The settings dialog unlocks the page
  live via `HistoryTab.refresh_master_enable`. The page now takes the
  `AppSettings` and the session recording tee.
- `cli_history.py` (`opcua-wb-history`) is no longer read-only-only: `--update
  insert|replace|delete` with `--entry ISO=VALUE` (repeatable) or `--from`/`--to`
  sends one `HistoryUpdate`, and it needs `--confirm` **and** the master enable
  (read from the persisted `AppSettings` through the `_master_enabled()` seam) —
  without either, nothing is sent and the refusal names the setting. A plain read
  stays unguarded. `--json` prints the versioned `opcua-wb-history-update`
  document; the read-back is reported as evidence, never as proof of persistence.

### Added — Phase 5, Increment 7 (Tests guarded checks, guarded CLI checks)
- The Tests page (`gui/tabs/tests_tab.py`, `Alt+8`) gains the fourth **guarded**
  surface: an optional **Guarded write && method call** box for operator-configured
  `write.*` / `method.*` targets. The bounded read-only check suite (discovery,
  browsing, reads, subscriptions, latency, opt-in recovery) always stays available;
  the guarded box sits behind the master enable. While it is off the whole box is
  disabled, a banner names the setting, a programmatic `_on_run` with targets still
  refuses and records a `guarded-operation`/`skipped` audit row, and the settings
  dialog unlocks the page live via `TestsTab.refresh_master_enable`. A ticked
  guarded run confirms through `operator_text.guarded_operation_confirmation`
  (through the stubbable module-level `ask_confirmation`), sends each listed target
  once through the single `write_service` path, and a configured-but-unticked run
  reports its targets as *skipped*, never performed. `allow_writes` is never
  persisted in a project, and loading a project clears the guarded box. The page
  now takes the `AppSettings` and the session recording tee.
- `cli_check.py` (`opcua-wb-check`) is no longer read-only-only: `--include-writes`
  with one or more `--write NODEID=VALUE` and/or `--call OBJECT|METHOD|ARGS`
  (repeatable, optional `--restore`) runs the guarded write / method-call checks,
  and it needs `--confirm` **and** the master enable (read from the persisted
  `AppSettings` through the `_master_enabled()` seam) — without either, nothing is
  sent and the refusal names the setting. A plain run stays read-only. The guarded
  confirmation (with the equipment warning) prints to stderr before the run and the
  canonical `opcua-functional-test-report` is printed as before.

### Added — Phase 5, Increment 8 (guarded headless CLIs)
- Four Qt-free guarded front ends join the headless set, each a thin adapter
  over the same services the guarded pages use, each registered as a
  `[project.scripts]` entry point:
  - `opcua-wb-write` (`cli_write.py`) previews one variable write always and
    sends it exactly once — with a read-back and an optional `--restore` —
    only with `--confirm` **and** the master enable; a refused preview or a
    missing confirmation sends nothing and exits 2.
  - `opcua-wb-nodes` (`cli_nodes.py`) performs one `--create` / `--delete` /
    `--attribute` change per invocation through the single node-management and
    attribute-write paths, behind `--confirm` **and** the master enable; one
    request, no batch, no undo, no retry.
  - `opcua-wb-file` (`cli_file.py`) reads a `FileType` device file unguarded
    (`--output`) and replaces one (`--input`) only behind `--confirm` **and**
    the master enable; each chunk is one method call sent once, and the
    bounded read-back prefix is evidence, never proof.
  - `opcua-wb-sequence` (`cli_sequence.py`) runs an operator-written
    `opcua-workbench-sequence` document: a `--dry-run` always stays available
    and sends nothing, a real run needs `--confirm` **and** the master enable.
- Every guarded refusal names the setting ("Allow guarded operations" /
  `guarded_operations_enabled`) and sends nothing; the master enable is read
  through each module's `_master_enabled()` seam, the same persisted setting
  the guarded pages follow.

### Added — Phase 5, Increment 9 (status reconciliation, Phase 5 complete)
- `README.md` and `AGENTS.md` now state **Phase 5 complete**: the guarded
  protocol modules, the guarded `client_service` façade, the four guarded GUI
  surfaces plus the Events condition buttons, and the four guarded headless
  CLIs are implemented and tested; the remaining phase is Phase 6 (release
  hardening and native bundles) per `PROMPT.md`.
- Fixed two guarded-CLI unit tests that read the master enable from the
  ambient (shared) settings file instead of pinning their own
  `_master_enabled()` seam: a GUI test that persists
  `guarded_operations_enabled = true` into the session-wide test config made
  the refusal tests pass the gate and reach the network. Each test now pins
  the seam off, the convention every sibling refusal test already followed.
- Phase 5 gates: full suite **1151 passed** (offscreen Qt, demo servers),
  unit 764, ruff clean, mypy clean (45 files), customization validator clean
  (21 files).

### Added — Phase 6, Increment 1 (CI workflow)
- `.github/workflows/ci.yml` runs the documented gates on every push to
  `main`/`devel_qn`, every pull request and on demand: a static job (ruff, the
  pure-module mypy gate, the customization validator and the CLI-registration
  test), the unit suite on a Python 3.11–3.13 matrix, the **full** suite on
  Linux (headless GUI + demo servers) with the Qt runtime libraries installed,
  and the unit suite on Windows. Superseded runs are cancelled.
- `.github/actions/install-qt-runtime` installs the system libraries a
  headless Qt process links against on a Linux runner (libEGL/libGL plus the
  xcb stack); a no-op on other platforms. The unit matrix needs no system Qt
  because its only PySide6 touch skips itself when the libraries are missing.
- Verified locally: the matrix command (`pytest tests/unit -n auto
  --dist loadscope`) is green (764) and the full-suite command
  (`pytest -n auto --dist loadscope`) is green (1151 in 3:13 on 8 cores).

### Added — Phase 6, Increment 2 (native bundles)
- `packaging/` holds three PyInstaller one-folder specs — the windowed GUI
  (`opcua-workbench`) and the Qt-free console bundles `opcua-wb-export` and
  `opcua-wb-compare` — each driven by a plain-script launcher. Every spec
  collects `asyncua` wholesale (its crypto/transport/client submodules import
  indirectly) and embeds the distribution metadata so a frozen build reports
  its real version rather than `0.0.0+unknown`; the GUI spec excludes the
  unused Qt bindings.
- `.github/actions/build-bundles` builds every spec (PyInstaller pinned
  `6.22.3` through `uv run --with`, so `uv.lock` stays untouched) and zips the
  results; `package.yml` builds and smoke-tests them on `ubuntu-22.04` (glibc
  2.35 floor) and `windows-latest`, and `release.yml` repeats that on a `v*`
  tag behind a version guard against `pyproject.toml` and attaches the zips to
  a GitHub Release.
- The smoke tests check the console bundles (`--version`, `--help`, and an
  offline NodeSet2 self-compare that must exit 0) and that the Linux GUI
  starts and stays up. The demo server and the guarded CLIs are deliberately
  **not** bundled — see `packaging/README.md`.
- Locally on Linux all three specs build and smoke-test green (measured
  225 MB GUI / 68 MB / 68 MB); the Windows paths run only in CI.

### Fixed — resize ergonomics
- Narrowing the window (or splitting two sessions side by side) no longer
  squashes the interface. Dense control rows — the Monitor, Events, History,
  Browser, Logs and unified-monitor toolbars and the collapsible option rows —
  now use a wrapping `FlowLayout` (`gui/flow_layout.py`): when a pane is too
  narrow for one line the row grows taller instead of clipping a label or
  button mid-word. A stretched field still fills its line, so a wide pane looks
  exactly as before.
- The status-bar message is an `ElidedLabel` (`gui/elided_label.py`): a long
  sentence (a layout report, a project path) elides with an ellipsis and keeps
  the full text in its tooltip and `text()`, rather than clipping silently.
- A headless probe (`scripts/probe_layout.py`) measures the symptom across the
  window at several sizes; the clipped-text count went from 96 to 0. Five
  regression tests in `tests/integration/test_gui_layout.py` pin the wrapping
  and eliding behaviour.
- Fixed a latent test-order dependency surfaced by the new tests: the
  auto-reconnect persistence test assumed the box started "on", but an earlier
  test in the same session could persist it "off" into the shared test config,
  making the toggle a no-op. The test now drives from a known state.
- Fixed the Windows unit job: the layouts-path test pinned only
  `XDG_CONFIG_HOME`, which `config_dir()` ignores on Windows (it reads
  `APPDATA`), so the assertion could never hold on a Windows runner. It now
  pins both variables to one directory, as `tests/conftest.py` does.

### Fixed — stuck-writer shutdown test under parallel load
- `test_a_stuck_writer_produces_partial_shutdown_never_a_hang` flaked under
  `pytest -n auto`: its fixed 3.0 s bound on `close()` was tight against the
  designed budget (the join timeout plus two close-path writes refused after
  the short close busy timeout), and the sqlite busy-handler sleeps overshoot
  on a loaded host. The test now proves the contract directly — the writer
  thread is still parked when `close()` returns — and keeps a bound that still
  catches the regression it guards (dropping the close-path PRAGMAs would make
  each close write wait out the full 5 s writer timeout).
