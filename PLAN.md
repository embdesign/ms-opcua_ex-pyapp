# PLAN — OPC UA Workbench

Product contract and phases: `PROMPT.md`. Working rules: `AGENTS.md`. Verified library facts:
`docs/api-verification.md`.

## 1. Delivered scope — Phases 0, 1 and the first Phase 2 increment

**Phase 0 — agent workflow and contract**

- `AGENTS.md` (project facts, verified commands, architecture constraints, pitfalls).
- Four scoped instructions under `.github/instructions/`, seven agents under `.github/agents/`,
  four skills under `.github/skills/`, and `docs/agent-workflow.md`.
- `scripts/validate_customizations.py` (stdlib only) plus `scripts/customization_allowlist.json`,
  with a `--self-test` that proves a broken file is reported.

**Phase 1 — bootstrap and vertical slice**

- uv project with pinned `asyncua==2.1.0`, `PySide6==6.11.3`, `cryptography==50.0.2`; hatchling,
  `src/` layout, ruff/mypy/pytest configuration.
- Pure domain: `models/` (common, discovery, graph, sessions, layout), `defaults.py`, `errors.py`,
  `config.py` (settings, connection settings, trust store), `project.py`, `layouts.py`,
  `logging_setup.py` (secret redaction, Qt-free log bus), `operator_text.py`.
- Protocol: `opcua/client_factory.py` (the only `Client` construction site), `node_reader.py`
  (bounded browse with continuation-point release, per-attribute reads), `security.py`,
  `service.py` (per-session composition root).
- Async: `gui/async_runner.py` (one loop in a thread, factory submission, `submit_call`,
  cancellation that never touches asyncio from the GUI thread).
- Shell: activity bar, split editor grid, Inspector and Log docks with stable ids, named-layout
  save/restore/reset, light/dark themes, model/view browser, honest "not built" activities.
- Demo server and `opcua-wb-demo-server` CLI.
- Tests: 68 unit + 11 integration (79 total), including the GUI slice, the lazy model, the Qt
  stability churn and the layering rules.
- CI workflow and the Qt runtime composite action.

**Phase 2 — first increment (2026-12-12)**

- `models/space.py`: `TraversalConfig` (clamped budget), `NodeRecord`, `Edge`, `AddressSpace` and
  `DownloadProgress`; a snapshot records `limits_hit`, `cancelled`, `inaccessible`,
  `references_not_included` and describes its own coverage.
- `opcua/traversal.py`: the single bounded breadth-first download (batched, concurrency-limited,
  cancellation-aware, no write). `opcua/node_reader.read_snapshots()` added as the one batched
  attribute reader shared by the inspector and the download.
- `exporters/`: versioned `opcua-workbench-address-space` JSON document and CSV writer; atomic
  writes; values and descriptions are only present when they were read.
- GUI: **Download & export…** on the Address space page opens an export editor (budget, depth,
  opt-in reads, progress, cancel, JSON/CSV export) whose status and coverage text state every cut.
- Tests: 80 unit + 20 integration (100 total), including the demo-backed download budget/depth/
  cancellation cases and the end-to-end GUI export.

**Phase 2 — second increment (2026-12-12)**

- `exporters/address_space_loader.py`: the only reader of a saved snapshot (format/version checked,
  unknown keys ignored, no invented facts; the document now records `inaccessible` and `errors` so
  a loaded snapshot keeps its honesty flags).
- `compare.py` + `models/comparison.py`: offline comparison by namespace URI + identifier over
  `node_class`/`data_type`/`value_rank`, opt-in values and descriptions, and references between
  nodes both snapshots contain. Counts stay complete when the row listing is capped.
- Scope honesty: different roots, a partial snapshot, unread values/descriptions and clipped
  references become warnings and clear `like_for_like`.
- `exporters/comparison.py`: versioned `opcua-workbench-comparison` JSON report.
- GUI: the **Compare** activity is now real — load two snapshots, choose the compared facts (the
  scope is always shown), read warnings and differences in a model-backed table, export the report.
- Tests: 100 unit + 25 integration (125 total), including namespace-index independence, the
  budget/depth/unread-value scope cases, and the end-to-end GUI comparison.

**Phase 2 — third increment (2026-12-12)**

- `models/server_status.py` + `opcua/diagnostics.py`: one read of ServerStatus, BuildInfo,
  NamespaceArray/ServerArray and the seven OperationLimits values; every field carries its
  StatusCode, and a Good-with-Null answer becomes "not stated by the server".
- `node_reader.read_value_payloads()`: the typed-value reader behind diagnostics (the inspector and
  the download keep using `read_snapshots`).
- `exporters/status.py`: versioned `opcua-workbench-server-status` JSON snapshot.
- GUI: **Server status…** on the Sessions page opens a read-only diagnostics editor (state, times,
  service level, auditing, shutdown, build info, array counts, operation limits, unstated facts)
  with Refresh and Export snapshot.
- Tests: 104 unit + 28 integration (132 total), including the demo's Null-valued standard nodes.

**Phase 2 — fourth increment (2026-12-13)**

- `models/monitor.py` + `opcua/monitor_session.py`: one user-started data-change subscription per
  session. `MonitorConfig` clamps the publishing interval, sampling interval, queue size and the
  kept row count; a refused node keeps its StatusCode instead of being dropped; a notification
  becomes a `MonitorSample` with value text, status and both timestamps. Nothing polls, nothing is
  retried, and `unsubscribe`+`delete` always run on stop.
- `WorkbenchService.start_monitor` / `monitor_add` / `stop_monitor`: the composition root owns the
  subscription, refuses a second monitor, and stops it before a disconnect.
- GUI: **Monitor…** on the Address space page opens the **Live monitor** editor (node list with
  add/remove, an `OptionsRow` naming every non-default interval, Start/Stop/Clear, a bounded
  table of samples, and a per-item accept/refuse line). Samples stream through a persistent runner
  listener, so they keep arriving after the start task completes.
- Tests: 109 unit + 33 integration (142 total), including the live sample, the refused-node, the
  second-monitor refusal, the disconnect-stops-subscription case and the end-to-end GUI monitor.

**Phase 2 — fifth increment (2026-12-13)**

- `models/event.py` + `opcua/event_session.py`: one user-started event subscription per session.
  `EventConfig` clamps the publishing interval, the server-side queue depth and the kept rows; a
  notification becomes an `EventRecord` that keeps every field the server filled in (standard
  fields plus nested paths such as `AckedState/Id`), and a field the server left empty is reported
  as *not stated*. Nothing polls, nothing is retried, and `unsubscribe` + `delete` always run.
- The demo server emits one severity-cycled event per second when updates are enabled
  (`Server.get_event_generator()` + `trigger(message=…)`), so the behaviour is observable without
  customer hardware.
- GUI: **Events…** on the Sessions page opens the **Live events** editor (notifier node, options,
  Start/Stop/Clear, a bounded table and the selected event's complete field list). Notifications
  stream through a persistent runner listener, so they keep arriving after the start task ends.
- Tests: 116 unit + 38 integration (154 total), including the event fields, the second-subscription
  refusal, the non-notifier refusal with its StatusCode, disconnect-stops-subscription and the
  end-to-end GUI event stream.

**Phase 2 — sixth increment (2026-12-13)**

- `models/condition.py` + `opcua/condition_state.py`: an on-demand read of the standard condition
  components (`AckedState`, `ConfirmedState`, `EnabledState` with their Boolean `Id`, plus the
  `Retain` property). It is a read, never a tracker: no event is used to infer a state, nothing is
  cached, nothing is subscribed and nothing is written. A component the node does not expose reads
  as *not exposed* (never `False`), and an unreadable one names its StatusCode.
- `node_reader.read_browse_names()`: one batched BrowseName read, so the state rows can carry the
  node's name instead of a bare NodeId.
- The demo server gains a structural `DemoAlarm` object (the standard component names with Boolean
  `Id` properties) so the read can be observed without hardware.
- GUI: **Condition state…** on the Address space page opens a read-only editor for the selected or
  start node with Read state / Refresh, the four facts and every problem named.
- Tests: 121 unit + 43 integration (164 total), including an exposed/missing mix, a node without
  any condition component, an unknown node, a re-read proving nothing changed and the GUI read.

**Phase 2 — seventh increment (2026-12-13)**

- `models/history.py` + `opcua/history_service.py`: the one `HistoryRead` implementation. One raw
  read per node with a bounded `NumValuesPerNode`; the result keeps the server StatusCode, every
  value with its own status and both timestamps, and whether a continuation point was returned. An
  empty answer is reported as "nothing in this request", never as "no history"; a result that
  reaches the requested bound is called bounded/unknown; a continuation point is released.
- The demo server historizes a dedicated `HistoryValue` with a seeded, spaced series, so a history
  read is deterministic without touching Temperature's documented value.
- GUI: **History…** on the Address space page opens the editor (node, optional time window over all
  stored values, value bound, Read/Refresh, the values and every limit named).
- Tests: 128 unit + 49 integration (177 total), including the seeded series, the bound/continuation
  case, an empty window, a node without history and the GUI read.

**Phase 2 — eighth increment (2026-12-13)**

- `trend.py` (pure): `build_trend_series(result)` extracts the single numbers of one history read in
  the order returned, counts the samples it skipped, and sets `time_based` only when every point has
  a timestamp (otherwise the chart uses row order rather than inventing a time).
- `gui/trend_chart.py`: paints that series only — no read, no subscription, no resampling — and
  states the range, the count and what was skipped.
- The History page shows the chart of the values it just read, with the skipped count in the
  problems line.
- Tests: 132 unit + 49 integration (181 total), including the skipped-value and no-timestamp cases.

**Phase 2 — ninth increment (2026-12-13)**

- `models/checks.py` + `opcua/checks.py`: the fixed read-only check list (`env.connection`,
  `env.server_status`, `env.namespace_array`, `protocol.browse_objects`,
  `protocol.read_browse_name`, `protocol.read_value`). A refused read is *failed* with its
  StatusCode, a missing prerequisite (no session, no demo namespace) is *skipped* with its reason.
- `reporting.py` (pure): versioned `opcua-workbench-check-report` JSON and HTML writers; every HTML
  value is escaped.
- GUI: **Checks…** on the Sessions page opens an editor with Run checks, the result table and
  JSON/HTML export through the worker executor.
- Tests: 137 unit + 53 integration (190 total), including a disconnected run (all skipped), a
  connected demo run (all passed) and the GUI export.

**Phase 2 — tenth increment (2026-12-13) — phase complete**

- `exporters/nodeset2.py`: UANodeSet XML writer for a snapshot — nodes with their class, BrowseName,
  DisplayName, Description, a Variable's DataType/ValueRank and the references it starts; a class
  NodeSet2 cannot express is skipped with a comment instead of being written as a wrong class, and a
  comment states the observation's budget (`complete`, values/descriptions read or not).
- `exporters/nodeset2_loader.py`: the only NodeSet2 reader (`xml.etree`, DOCTYPE refused, namespace
  URIs, alias resolution, unknown elements ignored). It invents no endpoint and no download root,
  and says so in the snapshot's `errors`.
- `exporters.load_snapshot_file()` is the single dispatcher for opening a saved snapshot (`.json`
  or `.xml`); Compare accepts both sides as either format, and **Export NodeSet2…** joins the
  download editor.
- Tests: 145 unit + 55 integration (200 total), including the escaping/class-skip rules, the
  DOCTYPE refusal, a real download round-trip and a NodeSet2 side compared with its own snapshot.

## 2. Module map

```
src/opcua_workbench/
  app.py                    GUI entry (lazy Qt import)
  defaults.py  errors.py  config.py  project.py  layouts.py
  logging_setup.py  operator_text.py
  models/                   checks common comparison condition discovery event graph history
                            server_status sessions layout space monitor
  compare.py                pure snapshot comparison
  trend.py  reporting.py    pure trend view and versioned check reports
  opcua/                    checks client_factory condition_state diagnostics event_session
                            history_service monitor_session node_reader security service traversal
                            ua_names
  exporters/                address_space address_space_loader comparison nodeset2
                            nodeset2_loader status (JSON + CSV + NodeSet2)
  gui/                      app async_runner theme activity dock_registry editor_grid
                            shell session_manager session_context browser_model trend_chart
                            inspector log_dock tab_notice table_clipboard
  gui/pages/                sessions address_space export compare monitor events condition history
                            checks server_status settings not_built
  demo/                     demo_server
```

## 3. Verification (2026-12-13)

| Gate | Result |
|---|---|
| `uv run ruff check src tests scripts` | clean |
| `uv run mypy` | clean (23 files) |
| `uv run pytest tests/unit -q` | 145 passed |
| `QT_QPA_PLATFORM=offscreen uv run pytest -q` | 200 passed |
| `python3 scripts/validate_customizations.py` | exit 0 |
| `uv run opcua-workbench --version` | prints `0.1.0` |
| `QT_QPA_PLATFORM=offscreen uv run opcua-workbench --self-check` | starts and exits through shutdown |

## 4. Deliberate limitations

- Read-only: no write, method call, node management or file transfer exists.
- The download reads values and descriptions only when ticked; a full demo tree takes tens of
  seconds because every node's attributes are read in bounded batches.
- Security: secure endpoints are selectable and refused without approved DER bytes; there is no
  approval dialog, no client-certificate creation and no chain/CRL reporting yet.
- One active session in the UI (the manager holds a list; side-by-side editing is Phase 3).
- Layout persistence covers dock geometry and the active activity; open editors and split
  proportions are in-memory only until Phase 3.
- Comparison, monitoring, events, condition state, history, trends and reports are not built yet
  (comparison is snapshot-only: export first, then load both sides; server status is one read with
  no history).
- No bundles, no Windows verification (the code is platform-neutral but only Linux was executed).

## 5. Next phases

- **Phase 2**: complete — bounded download, JSON/CSV/NodeSet2 export/import, comparison,
  diagnostics, live monitoring, events, condition state, history, trends, checks and reports.
- **Phase 3**: complete — settings registry and searchable editor, command palette and shortcut
  report, projects, model/view logs, focus/accessibility, system theme, switchable sessions, a full
  page set per session (multi-monitor behaviour unverified on this host).
- **Phase 4**: SQLite WAL storage core, the tap, the recording page and replay (landed), retention
  and streamed export.
- **Phase 5**: guarded writes/calls, sequences, Qt-free CLIs, the secure connection with its
  certificate approval, architecture tests.
- **Phase 6**: full gates, Windows tests, bundles, release workflow, native checks — the bundles
  and the workflows have landed; the operator's native platform checks remain.

**Phase 3 — first increment (2026-12-13)**

- `settings_registry.py` (pure): every persisted `AppSettings` field described once (key, title,
  description, kind, choices, Basic/Advanced), with search, `current_value`/`value_text` and an
  `apply_value` that refuses a managed key or a bad choice by name and changes nothing.
- The Settings page is now the searchable editor: a filter over the registry, a Basic/Advanced
  toggle, one widget per kind, read-only managed rows, and Apply → save. The theme is applied
  immediately; every other setting says it is read when it is next used.
- Tests: 156 unit + 56 integration (212 total), including field/registry parity, every refusal and
  the end-to-end editor (search, apply, managed row, unknown search).

**Phase 3 — second increment (2026-12-13)**

- `shortcuts.py` (pure): the command registry. Every window command is described once (id, title,
  category, key); `search()` powers the palette, `conflicts()` reports a shared chord without
  rebinding, and an unknown id is refused by name.
- `gui/command_palette.py` + `WorkbenchWindow.run_command`: `Ctrl+Shift+P` opens a modal filter over
  the registry and the chosen id runs through the same dispatcher the menu action uses. The File,
  View, Go and Help menus are now built from `_command_actions`, so no widget invents a key binding,
  and "Go" adds `Alt+1..6` for the activities.
- Tests: 164 unit + 58 integration (222 total), including a conflict-free shipped keymap, the
  duplicate/unknown refusals, palette filtering and execution, and every menu action resolving to a
  registry command.

**Phase 3 — third increment (2026-12-13)**

- `project.py` (already pure and versioned) is now reachable from the window: `project_state()`
  describes the portable intent (endpoint, start node, open page), `save_project()` writes it on the
  runner's executor, and `open_project()` loads it and fills the fields **without connecting**. The
  File menu gains Open/Save/Save-as as registry commands (`Ctrl+O`, `Ctrl+S`).
- Tests: 164 unit + 61 integration (225 total), including the round trip, the "no device activity"
  assertion, a newer-version refusal and the File-menu commands.

**Phase 3 — fourth increment (2026-12-13)**

- The Log dock's bound is now honest: `LogListModel.dropped` counts every evicted row, the count line
  names it (`N older line(s) dropped (keep M)`), and Clear resets the counter because the operator
  asked for it. Copying goes through `gui/table_clipboard.py`, so the dock no longer touches the
  clipboard itself.
- Tests: 164 unit + 64 integration (228 total), including the eviction, the reset and the rendered
  count line.

**Phase 3 — fifth increment (2026-12-13)**

- `gui/focus.py`: `F6`/`Shift+F6` (`view.focus_cycle`, `view.focus_cycle_back`) walk the visible
  regions — activity bar, active editor page, Inspector and Log — and skip a hidden dock. The cycle
  only moves focus; it never connects, subscribes or sends.
- Accessible names: the activity bar and its buttons (name = title + phase), both docks, the address
  space tree, the inspector table, the log list and every page data view.
- Tests: 164 unit + 66 integration (230 total), including the forward/backward walk, the hidden-dock
  skip and the accessible names of regions and views.

**Phase 3 — sixth increment (2026-12-13)**

- `defaults.THEMES` gains `system`; `gui/theme.py::resolve_mode` resolves it through
  `QStyleHints.colorScheme()` (dark when the platform says nothing) and `apply_theme` records the
  concrete palette plus the setting, so the settings editor can offer the choice. `gui/app.py`
  re-applies the theme when the platform reports a colour-scheme change.
- Tests: 164 unit + 69 integration (233 total), including the resolution, the recorded properties and
  the new choice in the settings registry.

**Phase 3 — seventh increment (2026-12-13)**

- Several sessions in one window: `file.new_session` (`Ctrl+N`) creates and activates a session,
  `view.next_session`/`view.previous_session` cycle the active one, and `SessionsPage.set_context`
  rebinds the page to it. A new or switched session is never connected, and `manager.shutdown()`
  releases every session. One page set remains (pages read `manager.active`), so true side-by-side
  panes are still open.
- Tests: 164 unit + 72 integration (236 total), including creation, switching both ways, the
  one-session message and the release on shutdown.

**Phase 3 — eighth increment (2026-12-13)**

- Each session gets its own **Sessions editor** (`SessionsPage(context=...)`, editor key
  `session:<id>:sessions`), so two panes can hold two connection forms at once. The editor keeps the
  context it was created with and is never rebound when another session becomes active; the shared
  inspection pages still act on the active session. A full page set per pane remains open.
- Tests: 164 unit + 72 integration (236 total), including two editors with distinct contexts, the
  reopen-on-switch behaviour and the release of both sessions on shutdown.

**Phase 3 — ninth increment (2026-12-13, phase complete)**

- A full page set per session: every session-bound page (Sessions, Address space) and every tool
  editor (server status, export, monitor, events, condition state, history, checks) is created per
  session and bound with `gui/pages/binding.py::bind_context`, so two panes can show two sessions
  side by side. Editor keys are `session:<id>:<activity>` / `session:<id>:tool:<kind>`;
  `window._pages` aliases the active session's pages and `shutdown()` closes them all.
- Tests: 164 unit + 73 integration (237 total), including two page sets and two monitor editors with
  isolated node lists and the switch back to the first session.
- Not exercised on this host: native multi-monitor behaviour (single-display Linux); everything else
  in the Phase 3 contract is covered.

**Phase 4 — first increment (2026-12-13)**

- `recording/` (pure): `schema.py` (versioned SQLite WAL document; `meta` identity, `batches`
  durability witness, row tables, `gaps`), `records.py` (row dataclasses plus `redact_row`) and
  `store.py` (`RecordingStore`: one writer thread, transactional batches, bounded queue that drops
  the newest row, `committed + dropped == offered`, gap evidence persisted). Format documented in
  `docs/recording-format.md`.
- Tests: 171 unit + 73 integration (244 total), including WAL identity, the newer/foreign document
  refusals, batch conservation, the drop-newest case with its gap row and the redacted event fields.

**Phase 4 — second increment (2026-12-13)**

- `recording/tap.py`: `RecordingTap` converts `MonitorSample`/`EventRecord` and connection/audit
  facts into rows — values as text before any truncation, event fields as redacted JSON, missing
  timestamps as `NULL` — and `RecordingSession` wires one store to one tap, recording its own
  start/stop transitions. `RecordingStore` gained `path`/`running` accessors so nothing reaches into
  its internals.
- Tests: 177 unit + 73 integration (250 total), including every conversion, the credential-stripped
  event fields and the session lifecycle.

**Phase 4 — third increment (2026-12-13)**

- The **Recording** editor (`gui/pages/recording_page.py`, opened from Sessions) starts and stops one
  `RecordingSession` per session, shows the live counters from `stats()` and lists every `gaps` row.
  The session's monitor and event editors are given a tap provider, so a value or event is stored as
  it arrives — before any GUI truncation. `RecordingStore.flush()` now waits for an in-flight batch as
  well as an empty queue (the race that made a store test flake under load).
- Tests: 177 unit + 77 integration (254 total), including an end-to-end recording of demo monitor
  values with the document identity, row counts and gaps checked afterwards, and the demo-server
  helper reporting a crashed start with its output instead of an anonymous timeout.

**Phase 4 — fourth increment (2026-12-14)**

- **Replay** (`recording/replay.py`, `ReplayController`): pull-based and clock-free — `take(delta_ns)`
  advances by what the caller reports and returns the rows that fell due, so nothing sleeps and a
  test drives it instantly. Pause, `seek()` (clamped, positions before the first row at the offset),
  and a bounded speed. The row count is bounded by `defaults.RECORDING_MAX_REPLAY_ROWS` and a
  truncated load says so; offsets are recording time, and the page names the drops the file records.
- **Reading is not writing.** `recording/schema.py::open_readonly()` opens with `mode=ro` and creates
  nothing; `recording/query.py` is the only reader. A foreign SQLite file is now refused as it is
  instead of being stamped with this format (a defect this increment found and fixed), a missing file
  is named, and `check_document()` turns "not a database"/"no recording tables" into a named refusal.
- The Recording page replays: Load recording, Play/Pause, a seek slider, 0.5×–10× speed and a
  bounded table (last 500 rows, evictions counted in the position line). A finished replay is
  *paused*, not still "playing".
- Tests: 194 unit + 79 integration (273 total), including the controller's offsets, speed bounds,
  seek/restart semantics and truncation, the read-only guarantee on a foreign file, and an offline
  replay of a recording in the window with no session connected.

**Phase 4 — fifth increment (2026-12-14)**

- **Streamed export** (`recording/export.py`): `export_json()` and `export_csv()` write a recording
  out as `opcua-workbench-recording-export` version 1, reading through
  `query.iter_value_rows()` in bounded chunks so nothing loads the file whole. Every export starts
  with a **coverage block** (source identity, sessions, nodes, span, written vs source rows, table
  counts, every gap and a truncation flag) computed before the rows stream; if a live recording
  grows meanwhile the block says the numbers differ. CSV prints the same block as `#` lines before
  the header, because a CSV with hidden gaps would look complete.
- The Recording page exports both formats through the worker executor and states the coverage in its
  status line.
- Tests: 200 unit + 80 integration (280 total), including the coverage block, filters, a bounded
  export, the gap wording in both formats, an empty recording, a 1200-row streaming export and the
  export buttons writing a real file.

**Phase 4 — sixth increment (2026-12-14)**

- **Retention** (`recording/retention.py`) is off by default and always a plan: `plan_retention()` is
  pure (file facts plus one clock reading) and returns one decision per file with its reason (age,
  size oldest-first, in use, within the limits); `apply_retention(plan, authorized_by=...)` deletes
  only the planned files, needs a non-empty authorisation and reports a vanished file as a problem.
- The **Recordings** library (`gui/pages/recordings_page.py`) replaces the placeholder activity: it
  lists every recording with its value/gap counts, marks a file that is not a recording (and never
  plans it for removal), shows the policy in words, and removes files only after
  `operator_text.retention_confirmation_text` is confirmed. A recording a session is still writing is
  protected.
- Settings gained `recording_retention_enabled` (off), `..._days` and `..._megabytes`, described once
  in `settings_registry.py` with a new bounded `NUMBER` kind; the settings document is version 2 and
  a version 1 file still loads with retention off.
- Tests: 212 unit + 84 integration (296 total), including the planner's reasons and bounds, the
  named authority, the protected file, the confirmed and declined deletion, and the library listing a
  foreign file without offering to remove it.

**Phase 5 — first increment (2026-12-14)**

- **The one write path** (`opcua/write_service.py`): `prepare_write()` reads a node's DataType,
  ValueRank and current value once and types the text for that node — the OPC UA built-in types only,
  with a JSON list for an array node — and a value that does not parse comes back with a `problem`
  and can never be sent. `send_prepared_write()` builds one `ua.WriteValue` for the Value attribute,
  sends it **once**, and reads the value back as evidence: a Bad StatusCode is a refusal, a read-back
  that differs is reported, a timeout is `outcome_unknown`, and a cancelled send propagates so the
  caller can record it as unknown.
- `models/writes.py` holds the vocabulary: `WriteAuthority` (keyword-only, non-empty, no default),
  `WritePreview`, `WriteOutcome` (`written`/`refused`/`outcome_unknown`/`not_sent`) and `WriteResult`.
  `WorkbenchService.write_preview`/`write_node_value` are the only session entry points.
- Architecture tests: nothing but `write_service.py` may build a `WriteParameters`/`NodesToWrite`
  request, and the sender's authority argument may not have a default or be null-able. The verified
  asyncua write facts are recorded in `docs/api-verification.md`.
- **Method calls** stay in the same module: `prepare_call()` resolves the method's own
  `InputArguments` property by its standard browse name, types each argument from the declared
  DataType, and refuses a wrong argument count or an unparsable argument before anything is sent;
  `send_prepared_call()` sends one `Call` and reports the StatusCode, the server's per-argument
  result and any output arguments. A timeout is `outcome_unknown` because a method may have had an
  effect even when the answer was lost. `WorkbenchService.call_preview`/`invoke_method` are the only
  entry points, and the boundary test forbids a second `CallMethodRequest` builder.
- Tests: 245 unit + 84 integration (329 total), including typing per built-in type, arrays, a refused
  DataType, one send only, refusal, read-back mismatch, an unconfirmed read-back, timeout and
  cancellation, and for calls: the method's own argument list, a wrong count, an unparsable
  argument, a method with no argument list, output arguments, a refusal, a timeout and a
  cancellation.

**Phase 5 — second increment (2026-12-14)**

- **The guarded-operations master enable**: `AppSettings.guarded_operations_enabled` (off by default,
  described once in `settings_registry.py` as "Allow guarded operations"). The Settings page now emits
  `setting_applied(key)` so the guarded page follows the setting without a restart.
- **The Write & call page** (`gui/pages/write_page.py`, activity **Write & call**, `Alt+7`, one page per
  session): a value write group and a method call group. Previews always work and send nothing; the
  two send buttons are disabled while the master enable is off, a banner names the setting, and a
  programmatic send still refuses and records a `guarded-operation`/`skipped` audit row on the
  session's recording. Each confirmed send uses `WriteAuthority("operator-dialog", "Write & call
  page")`, the confirmation texts in `operator_text.py`, and records the outcome as an audit row.
- **The demo server** gained the only two nodes a client may change: a writable `Setpoint`
  (`AccessLevel` 3, set through the server's own address space) and `AddToSetpoint`, a method that
  adds its argument to the setpoint and returns the result — so the guarded path has something honest
  to exercise. Everything else in the model stays read-only on purpose.
- Three verified asyncua facts were corrected in `docs/api-verification.md` while wiring this: a Call
  request needs `ua.Variant` arguments (not raw values), `ua.AccessLevel` is an enum of bit *indices*
  (the mask is built by shifting), and asyncua ships two different `Argument` classes so the reader is
  duck-typed. The About text now says what is true: the Write & call page is one device-changing
  surface, guarded by the master enable.
- Tests: 248 unit + 88 integration (336 total), including the guard's live refresh, the skipped
  audit row, a confirmed write read back from the demo server, a declined confirmation, a wrong
  argument count refused at the preview and a confirmed call returning `12.5`.

**Phase 5 — third increment (2026-12-15)**

- **Sequence documents** (`sequence_document.py`, pure): a versioned `opcua-workbench-sequence`
  document with `${name}` inputs, `assert` preconditions, a gate (`on`/`off`/`verify`) and steps of
  kinds `call`, `delay`, `write` and `expect` (with an optional `tolerance` and `optional` flag).
  `dry_run()` describes the whole run without a session. Everything this build cannot do is refused
  **by name** when the document is read — an unknown step kind, a browse `path`, a `method_name`
  lookup, a gate `keepalive`/`every_s`, `on_failure: continue` — never skipped quietly at run time.
- **The runner** (`opcua/sequence_runner.py`): preconditions first (a failing one stops the run before
  the gate is taken), the gate taken and verified, the steps in order, the gate released in a
  `finally` — including after a failure and after a cancellation — with the release outcome reported.
  The first failed step aborts the run; nothing is retried or rolled back. Every write and call goes
  through the one write path with the caller's `WriteAuthority`, and the boundary test forbids the
  runner from building a request of its own. `WorkbenchService.run_sequence` refuses a second
  concurrent run in one session.
- Expectations compare by the **node's own type** (the DataType comes from `write_preview`): a Double
  `10.0` equals `10`, a tolerance widens a numeric comparison, and anything else is exact text — so a
  String `10` never matches `10.0`.
- Tests: 278 unit + 91 integration (369 total), including the document's refusals and dry run, the
  runner's gate ordering, release-after-failure, release-after-cancellation, skipped optional
  expectation and type-aware comparison, and a real run against the demo server that writes 12.5,
  calls `AddToSetpoint(1.5)` and expects 14.0.

**Phase 5 — fourth increment (2026-12-15)**

- **The Sequences page** (`gui/pages/sequence_page.py`, one page per session, activity `sequences`):
  loads an `opcua-workbench-sequence` document through `AsyncRunner.submit_call()`, shows its
  declared inputs as editable fields (defaults prefilled), and dry-runs it without a session or a
  send. A run sits behind the default-off guarded-operations master enable and its own confirmation
  with `operator_text.sequence_run_confirmation`; it calls `WorkbenchService.run_sequence`, shows
  every step and gate outcome, can be cancelled, and records its result and guard refusal as audit
  rows. A cancelled run says the gate release was attempted and that nothing was rolled back.
- The shell creates `sequences` per session like `write` and refreshes both guards when the setting
  changes. About and operator text now name the two guarded surfaces and leave only node management,
  file transfers and the headless write commands unbuilt.
- Tests: 279 unit + 95 integration (374 total), adding the sequence page's guarded dry run and input
  override, refusal of a foreign document, declined and confirmed runs against the demo server, and
  cancellation of a delayed run.

**Phase 5 — fifth increment (2026-12-15)**

- **Node management** (`models/nodes.py`, `opcua/node_management.py`, `gui/pages/node_page.py`,
  activity `nodes`, `Alt+8`): a preview reads the parent (or node) and its children once and refuses
  a duplicate browse name, an unsupported class/DataType or a namespace-0 delete. An add is one
  `AddNodesItem` — Object via Organizes/BaseObjectType or Variable via HasComponent/
  BaseDataVariableType with read/write access, an explicit requested NodeId and a built-in scalar
  DataType — read back by the server-returned NodeId; a delete is one `DeleteNodesItem` with
  `DeleteTargetReferences=true`, says its children are not deleted and reports the read-back status.
  Both sit behind the default-off guarded-operations master enable, ask their own confirmation in
  `operator_text.py`, record audit rows and require a keyword-only `WriteAuthority`.
- The demo username (`demo`/`demo-pass`) is Admin so asyncua's Admin-only NodeManagementService is
  exercisable; anonymous stays a plain user. Verified asyncua facts (item fields, null NodeId
  generation, service fault for a non-admin, no cascade delete) are in `docs/api-verification.md`.
- Architecture tests forbid a second AddNodes/DeleteNodes request builder and require an authority
  on both senders. Tests: 294 unit + 104 integration (398 total), adding preview refusals, timeout,
  refusal and service-fault outcomes, read-back evidence, demo add/delete and children left in
  place, and the page's guarded preview, confirmation, decline and audit row.

**Phase 5 — sixth increment (2026-12-15)**

- **Metadata writes** on the one write path (`write_service.prepare_metadata_write` /
  `send_prepared_metadata_write`, `models/writes.py` `MetadataPreview`/`MetadataResult`): one
  `Description`, `DisplayName` or `BrowseName` write per send, typed (`LocalizedText` or
  `QualifiedName`), never retried, read back as evidence; any other attribute is refused by name.
  The guarded **Write & call** page gains a Metadata write section behind the same master enable,
  its own confirmation in `operator_text.py`, audit rows and a keyword-only `WriteAuthority`.
- The asyncua attribute-server facts (per-item `BadUserAccessDenied` for a non-Admin metadata
  write, BrowseName/DisplayName reference sync, demo `Line1` BrowseName namespace 0) are recorded in
  `docs/api-verification.md`.
- Tests: 305 unit + 111 integration (416 total), adding preview typing/refusals, one-send/read-back
  evidence, timeout/refusal/unreadable read-back, demo Description/DisplayName/BrowseName writes,
  anonymous refusal, and the page's guarded preview, confirmation, decline and audit row.

**Phase 5 — seventh increment (2026-12-31)**

- **Bounded device-file transfers** (OPC UA Part 20 `FileType`): `opcua/file_transfer.py` resolves
  `Open`/`Read`/`Write`/`Close` from the object's own Method children by browse name, prepares and
  sends every call through `write_service.prepare_call`/`send_prepared_call` (typed from the
  server's own `InputArguments`, one send, no retry) and closes the handle in a `finally`. The total
  size, one chunk and a read-back prefix are capped in `defaults.py`; a read that reaches the cap
  says it stopped there, and a write reads a bounded prefix back as evidence, never proof. `models/files.py` owns the vocabulary (`FileOutcome` = `downloaded`/`uploaded`/`incomplete`/`refused`/
  `outcome_unknown`/`not_sent`); `WorkbenchService.read_device_file`/`file_write_preview`/`write_device_file` are the only session entry points.
- The demo server gained a FileType-shaped `DeviceFile` object under `DeviceConfig` (four methods,
  the `DEMO_FILE_CONTENT` buffer); a shorter write opens with `Write|EraseExisting` so the old tail
  cannot survive. `CallResult.output_payloads` now carries the server's plain output values,
  because `CallResult.outputs` is truncated display text (a 4 kB chunk would not survive it). The
  verified asyncua facts (`ua.OpenFileMode` values, `add_method` publishing `InputArguments`, the
  callback shape, the ByteString-hex typing of the one write path) are in `docs/api-verification.md`.
- The guarded **Write & call** page gained a Device file group: **Read file** is unguarded because
  it stores nothing on the device, while **Write once…** sits behind the default-off master enable
  and `operator_text.file_write_confirmation`, records audit rows and names its `WriteAuthority`.
- Architecture tests forbid a second `OpenFileMode` user (the demo server excepted) or a
  file-transfer sender without a defaultless authority, and require every call to go through the
  one write path. Tests: 330 unit + 122 integration (452 total).

**Phase 6 — fifth increment (2026-12-31)**

- **The release check was run** against the working tree (`.github/skills/release-check`): gates
green in one tree state, version `0.1.0` from distribution metadata, formats unchanged this session,
`CHANGELOG.md` given a dated `[0.1.0] - 2026-12-31` section, the three bundles rebuilt from this
source with PyInstaller 6.22.3 (195 MB / 43 MB / 43 MB) and the smoke commands of
`.github/actions/smoke-bundles` re-run on them (versions, both offline comparisons, windowed
`--self-check`). The evidence table is in `HANDOFF.md`.
- **Three findings fixed**: the activity-bar tooltips and accessible names showed a delivery-phase
number (`ActivitySpec.phase` removed, the names are the activity title, the unreachable
`NotBuiltPage` and `operator_text.not_built_notice` deleted, an unknown activity is a `KeyError`),
and `GUARDED_SURFACE_NOTE` claimed the headless write commands were “not built yet” — it now
names `opcua-wb-write`/`nodes`/`file`/`sequence` and their `--confirm` plus master enable.
Tests pin both (activity names and tooltips carry no phase; the note names the commands).
- Proposed release: `0.1.0`, tag `v0.1.0`. Nothing was committed, tagged, pushed or published —
the release awaits the operator's written authorization. Tests: 440 unit + 160 integration
(600 total).

**Phase 6 — fourth increment (2026-12-31)**

- **Secret sentinels are swept, not asserted.** `tests/unit/test_secret_sentinels.py` and
  `tests/integration/test_secret_sentinels.py` write a sentinel password through every surface that
  reaches a file or a stream and scan the bytes afterwards: the recording database and its WAL, the
  JSON/CSV exports with credential-shaped event fields, the log bus, the saved log file, and what a
  headless command prints for a login that succeeded and for one the server refused.
- **The sweep found three real gaps, now closed.** (1) `register_secret()` existed but was never
  called: `cli.read_secret` now registers the password it read (environment or prompt) and
  `client_factory.open_session` registers every secret an attempt uses, whichever surface read it.
  (2) The CLI's own stderr handler had no redaction filter: `logging_setup.redaction_filter()` is now
  public and `cli.configure_logging` attaches it, so a console command redacts like the GUI log bus.
  (3) A server refusal of the identity (asyncua `UaStatusCodeError`) escaped as a traceback: the one
  client factory translates it into a `ConnectionFailedError` naming the StatusCode, and
  `cli.run_command` maps any unnamed fault to one `error: Type: message` line with exit code `1`
  (the traceback is logged with `--verbose`).
- **A flaky test was made deterministic.** The killed-process test no longer relies on a tight offer
  loop reaching three committed batches before the machine gets busy: the child waits for the third
  batch (with a deadline) and stops offering while the queue is full.
- Tests: 440 unit + 160 integration (600 total).

**Phase 6 — third increment (2026-12-31)**

- **Connection transitions reach the recording.** `SessionsPage` takes the same `tap_provider` seam
the monitor, event and guarded pages use (wired in `shell._sessions_editor` to `_tap_for`), and
notes `connected` (with the URL the session actually used) in `_on_connected` and `disconnected`
in `_on_disconnected`. The tap is looked up on every call, so a recording started after a
connection covers only the transitions from then on — nothing is invented for the time before it
started, and a transition row never carries a credential.
- Tests: an integration test records across a connect and a disconnect against the demo server and
asserts the `transitions` rows read `recording`, `connected`, `disconnected`, `recording-stopped`
with the same endpoint twice. Tests: 433 unit + 157 integration (590 total).

**Phase 6 — second increment (2026-12-31)**

- **A recording write failure is reported, not hidden.** `RecordingStore` still rolls the failing
  batch back as a whole; now it also stops the writer instead of letting the thread die silently:
  `StoreStats` gains `failed`/`failure`, the rows of the failed batch, the rows still queued and
  every row offered afterwards are counted as dropped (so `committed + dropped == offered` still
  holds), `flush()` returns `False` for a failed store, and a row offered to a stopped or closing
  store is refused rather than queued forever. Rows offered while the store is closing are refused
  too, so the stop path cannot lose a row uncounted.
- **`close()` never hangs**: a writer that already stopped is joined at once, a wedged write gets a
  bounded stop request and keeps its connection (closing a connection a thread is using would be
  worse), the writer thread is a daemon, and the rollback and close of a connection whose disk is
  failing tolerate failing too.
- **The Recording editor** names the failure in its count line and once in its status line (“The
  recording stopped writing …”), stops its timer and stops claiming to record; there is no retry,
  because a disk that stayed full would only produce another guess.
- **Tests**: `tests/unit/test_recording_durability.py` — a process killed with `os._exit` leaves
  only complete batches (integrity check, `batches.rows` equal to the stored rows, no orphan row,
  the read-only path still accepts the file), a full-disk `COMMIT` failure, a failure after one
  committed batch, a healthy store reporting no failure, and a wedged writer whose `close()`
  returns and whose row is still written once the disk moves; plus the Recording page reporting
  the failure (integration). Tests: 433 unit + 156 integration (589 total).

**Phase 6 — first increment (2026-12-31)**

- **Standalone bundles**: three PyInstaller specs in `packaging/` — `opcua-workbench` (windowed
  GUI), `opcua-wb-export` and `opcua-wb-compare` (console, Qt-free) — each with a launcher under
  `packaging/launchers/`, `asyncua` collected wholesale and the distribution metadata embedded (a
  frozen build that lost it would report `0.0.0+unknown`). Built and smoke-tested on this host:
  `--version` reports `0.1.0`, the frozen export downloads from a demo server, the frozen
  comparison compares both sample files offline and the windowed bundle exits 0 through
  `--self-check`. `packaging/README.md` records the measured sizes (195 MB / 43 MB / 43 MB), the
  glibc 2.35 floor (`ubuntu-22.04`), the Linux runtime libraries and what a bundle does not
  contain.
- **CI**: `.github/actions/build-bundles` builds every spec with a pinned PyInstaller (`6.22.3`,
  through `uv run --with` so `uv.lock` is untouched) and writes one zip per bundle;
  `.github/actions/smoke-bundles` checks the reported version against `pyproject.toml`, runs
  `--help`, compares the two committed sample snapshots with themselves offline and starts the
  windowed bundle through `--self-check`. `package.yml` builds both platforms on push/PR and
  uploads the artefacts; `release.yml` does the same on a `v*` tag, guards the tag against the
  `pyproject.toml` version and attaches the archives to the GitHub Release. Nothing is tagged,
  pushed or published by a developer run.
- **Sample snapshots**: `scripts/generate_example_snapshot.py` downloads a bounded sample from the
  local demo server and writes `examples/demo-address-space.json` (169 nodes, complete, roots
  `i=85`) and `examples/demo-nodeset2.xml`, so the frozen comparison can be smoke-tested without
  Python, a server or a display. `tests/unit/test_packaging.py` pins the contract: every spec names
  a registered entry point and an existing launcher, the console specs exclude Qt, the pinned
  PyInstaller version, the smoke coverage of every bundle and sample, and the release version
  guard. Tests: 428 unit (+9); the integration suite is unchanged at 155 (583 total).

**Phase 5 — twelfth increment (2026-12-31)**

- **The GUI secure connection with one explicit certificate approval.** Discovery keeps the
  certificate bytes an endpoint advertised (`EndpointInfo.certificate_der`, excluded from `to_dict`
  and `repr`), the new pure `certificates.py` describes them (subject, issuer, serial, the validity
  state at a given moment, SHA-256; `pem_text`/`der_from_pem`/`fingerprint`; `summarise` returns
  `None` for bytes that are not a certificate and never raises) and the new
  `gui/certificate_dialog.py` shows that summary with the endpoint and the fingerprint, with
  **Refuse** as the default button. `ask_certificate_approval` stays a module-level function so a
  test can stub the dialog.
- The **Sessions** page gained endpoint selection (`_on_endpoint_selected` fills the URL field and
  names the policy/mode plus the advertised fingerprint) and a *Security and identity* group (user,
  a memory-only password, client certificate and key with a file picker), and it is the one
  approval decision: an endpoint whose advertised fingerprint is already in the trust store
  connects with the advertised bytes, otherwise the dialog asks about exactly this fingerprint, an
  approval stores `(fingerprint, subject, PEM)` in the trust store on the executor and then
  connects, and a refusal stores nothing and connects nothing. An advertised fingerprint that does
  not match the advertised bytes, a certificate this build cannot read and an endpoint advertising
  none are refused with the texts in `operator_text.py` (`certificate_approval_text`,
  `certificate_unreadable_text`, `certificate_not_advertised_text`).
- The demo server CLI accepts `--certificate FILE` and `--private-key FILE` (and refuses one
  without the other), so tests can start a secure demo. `docs/api-verification.md` records the
  verified facts: asyncua picks PEM by the `.pem` suffix, a server with a certificate and key
  advertises every secure policy with the same certificate DER, and asyncua validates no chain and
  no revocation. Architecture tests pin the one GUI approval place (the Sessions page; the dialog
  only shows) and keep `certificates.py` in the pure-module and typing gates. Tests: 419 unit +
  155 integration (574 total).

**Phase 5 — eleventh increment (2026-12-31)**

- **The read-only and live twins**: `opcua-wb-check` (the fixed read-only checks once, plus
  the versioned check report or escaped HTML through `reporting.py`), `opcua-wb-conditions`
  (standard condition components once per node; *not exposed* stays `null`, and a node that
  exposes none is the only failure), `opcua-wb-history` (one bounded raw window, default the
  last hour, with the service's own wording for an empty window and a continuation point),
  `opcua-wb-monitor` and `opcua-wb-events` (one user-started subscription each, printed as it
  arrives, removed in a `finally` after `--duration`/`--count`/Ctrl+C; a refused node is
  named and the command exits 1 when nothing was accepted).
- Every one of them is a thin adapter over `WorkbenchService` (`run_checks`,
  `read_condition_states`, `read_history`, `start_monitor`/`stop_monitor`,
  `start_events`/`stop_events`): no polling loop, no write path, no retry.
- Tests: 407 unit + 148 integration (555 total).

**Phase 5 — tenth increment (2026-12-31)**

- **The guarded headless commands**: `cli.require_guard` decides a CLI send in one place —
  `--confirm` on the command **and** the machine-local guarded-operations master enable (off by
  default) — refuses by naming what is missing before connecting, and returns the
  `WriteAuthority` the senders record. `opcua-wb-write` previews and sends one value, one
  metadata attribute (`Description`/`DisplayName`/`BrowseName`), one explicit restore or one
  method call; `opcua-wb-nodes` previews and sends one add or one delete; `opcua-wb-file` reads a
  `FileType` file unguarded (a read stores nothing) and guards a UTF-8 text write;
  `opcua-wb-sequence` dry-runs without a session and runs behind the guard, gate in a `finally`.
- Every adapter calls the same service entry points the guarded pages use
  (`write_preview`/`write_node_value`, `metadata_write_preview`/`write_node_metadata`,
  `restore_preview`/`restore_node_value`, `call_preview`/`invoke_method`,
  `node_add_preview`/`add_node`/`node_delete_preview`/`delete_node`,
  `read_device_file`/`file_write_preview`/`write_device_file`, `run_sequence`). The boundary
  tests keep the master enable out of every `cli_*.py` but `cli.py`, require a defaultless
  `WriteAuthority` in the guard, and require each guarded command to call the guard.
- Tests: 392 unit + 141 integration (533 total).

**Phase 5 — ninth increment (2026-12-31)**

- **The first Qt-free headless commands**: `cli.py` holds the shared plumbing (connection flags,
  a password read only from `--password-env` or a terminal, certificate approval through
  `--server-certificate` or the trust store with no trust-on-first-use, progress on stderr, the
  exit codes 0/1/2/130 and the versioned `opcua-workbench-cli` summary document), and one module
  per command is a thin adapter over the same `WorkbenchService` method and the same exporters
  the GUI uses: `cli_export.py` (`opcua-wb-export`: bounded download, the output suffix chooses
  `.json`/`.csv`/`.xml`), `cli_read.py` (`opcua-wb-read`: the Inspector's attributes with their
  status, exit 1 when the server refused a node), `cli_status.py` (`opcua-wb-status`:
  ServerStatus/BuildInfo/OperationLimits with unstated facts named) and `cli_compare.py`
  (`opcua-wb-compare`: offline, never connects, 0 = no differences, 1 = differences, 2 = a file
  or flag was refused).
- `opcua/security.py` gained `known_policies()` and `policy_uri_from_label()` so a policy name or
  URI maps onto one canonical URI and an unknown or ECC policy is refused by name. The
  registration test now requires every `cli_*.py` module to be a registered, documented, Qt-free
  entry point, and the boundary test forbids a CLI from constructing a client or a request.
- Tests: 377 unit + 136 integration (513 total).

**Phase 5 — eighth increment (2026-12-31)**

- **Explicit restore** of the value a confirmed write replaced, through the same single write path:
  `WritePreview.restorable_text` is the previous value as the text `parse_value` accepts back (a
  built-in scalar as it is, an array as its JSON list; empty when the value cannot be typed again),
  and `write_service.prepare_restore` types it from the node's own DataType into the same
  `WritePreview` the one sender sends. `models/writes.py` adds `RestorePreview`; the session entry
  points are `WorkbenchService.restore_preview`/`restore_node_value`, and the sender delegates to
  `write_service.send_prepared_write` (the boundary test pins that and the three-sender count
  stays).
- The **Write & call** page records the previous value after a confirmed value write, shows it
  with the time it was read, and offers **Preview restore** (a fresh read that types it again) and
  **Restore once…** behind the same master enable and `operator_text.restore_confirmation`, with
  an audit row. Nothing is restored automatically; a declined confirmation, a value that no longer
  types or a read-only node sends nothing (the last is refused by the server). Tests: 342 unit +
  128 integration (470 total).
