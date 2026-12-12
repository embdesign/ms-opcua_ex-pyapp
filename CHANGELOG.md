# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); the version is read from
the installed distribution metadata (`pyproject.toml` is the only place to bump it).

## [0.1.0] - Phases 1–2 (in progress)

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
