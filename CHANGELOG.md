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
