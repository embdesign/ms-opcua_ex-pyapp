# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses semantic versioning.

## [Unreleased]

## [0.1.0] - 2026-12-31

First release: the phases in `PLAN.md` are delivered — the multi-session workbench, the bounded
address-space download and comparison, monitoring/events/conditions/history, the SQLite WAL
recording with replay, export and retention, the one write path with its guarded pages, the
Qt-free headless commands and the GUI secure connection with explicit certificate approval, plus
the PyInstaller bundles and release workflow.

### Fixed

- Phase 6 (fifth increment): **release-check fixes**. The activity bar no longer shows a
  delivery-phase number: its button tooltips and accessible names are the activity title, the
  `phase` field is gone from `ActivitySpec`, and the unreachable `NotBuiltPage` placeholder and
  `operator_text.not_built_notice` are removed (an unknown activity is now a `KeyError`).
  `operator_text.GUARDED_SURFACE_NOTE` no longer claims the headless write commands are “not built
  yet” — it names them and says each needs `--confirm` and the same master enable.
- Phase 6 (fourth increment): **secret sentinels are swept across every surface**, and the sweep
  closed three gaps. A password read by a headless command (`--password-env` or a prompt) is now
  registered with the eager log redactor the moment it is read, and every secret a connection
  attempt uses is registered in the one client factory, so a log line naming the value loses it. The
  CLI's stderr handler now carries the same redaction filter as the GUI log bus
  (`logging_setup.redaction_filter()`). A server that refuses the identity (`BadUserAccessDenied`) is
  reported as a named `ConnectionFailedError` instead of a traceback, and any unnamed fault in a
  headless command prints one `error: Type: message` line and exits `1`.
- Phase 6 (third increment): **connection transitions are recorded**. The Sessions page notes
  `connected` and `disconnected` (with the endpoint URL, never a credential) into the session's
  running recording through the same tap provider the monitor, event and guarded pages use; a
  recording started later covers only the transitions from then on.
- Phase 6 (second increment): a **recording write failure is reported, not hidden**. A batch that
  cannot be written (a full disk, a disk error) is rolled back as a whole and the writer stops with
  a named reason instead of letting the thread die silently: `StoreStats` carries `failed` and
  `failure`, the rows of the failed batch, the queued rows and every row offered afterwards count
  as dropped (`committed + dropped == offered` still holds), `flush()` returns `False` for a failed
  store and a row offered to a stopped or closing store is refused. `close()` never hangs on a
  wedged write, and the Recording editor names the failure, stops its timer and stops claiming to
  record. Tests cover a process killed without closing (only complete batches survive), a
  full-disk failure, a failure after a committed batch and a blocked write.

### Added

- Phase 6 (first increment): **standalone bundles and the release workflow**. Three PyInstaller
  specs under `packaging/` build `opcua-workbench` (windowed), `opcua-wb-export` and
  `opcua-wb-compare` (console, Qt-free) with the distribution metadata and `asyncua` embedded;
  `.github/actions/build-bundles` builds every spec with a pinned PyInstaller `6.22.3` and zips
  one archive per bundle, `.github/actions/smoke-bundles` checks the reported version, runs
  `--help`, compares the two committed sample snapshots offline and starts the windowed bundle
  through `--self-check`. `package.yml` uploads the Linux and Windows archives on every change;
  `release.yml` builds them on a `v*` tag, refuses a tag that is not the `pyproject.toml`
  version and attaches the archives to the GitHub Release. `scripts/generate_example_snapshot.py`
  regenerates `examples/demo-address-space.json` and `examples/demo-nodeset2.xml` from the local
  demo server; `tests/unit/test_packaging.py` pins the packaging contract.
- Phase 5 (twelfth increment): the **GUI secure connection with explicit certificate approval**.
  Endpoint discovery now keeps the certificate bytes each endpoint advertised
  (`EndpointInfo.certificate_der`, never written into a document), the new pure `certificates.py`
  describes them (subject, issuer, serial, validity state, SHA-256) and the new
  `gui/certificate_dialog.py` shows that description next to the endpoint and fingerprint with
  **Refuse** as the default button. The **Sessions** page selects the advertised endpoint (policy,
  mode, fingerprint), takes an optional user name and a memory-only password plus the client
  certificate and key, and decides: an already trusted fingerprint connects with the advertised
  bytes, a new one asks once, stores `(fingerprint, subject, PEM)` in the trust store and connects,
  and a refusal or an unreadable or missing certificate connects nothing. A certificate that is
  not the one that was approved is refused rather than accepted because it was seen.
  `opcua-wb-demo-server` gains `--certificate FILE` and `--private-key FILE`.
- Phase 5 (eleventh increment): the remaining **read-only and live headless commands**.
  `opcua-wb-check` (`cli_check.py`) runs the fixed read-only checks once and writes the same
  versioned check report (`--output *.json`) or escaped HTML (`*.html`) the Checks dialog does;
  `opcua-wb-conditions` (`cli_conditions.py`) reads the standard condition components once and
  keeps *not exposed* as `null`, never `false`, exiting 1 only when a node exposes no condition
  component at all; `opcua-wb-history` (`cli_history.py`) reads one bounded raw history window
  (default: the last hour) and names an empty window or a continuation point; `opcua-wb-monitor`
  and `opcua-wb-events` (`cli_monitor.py`/`cli_events.py`) open one user-started subscription,
  print each notification (one JSON object per line with `--json`) and always remove the
  subscription again after `--duration`, `--count` or a cancellation. No write path and no
  polling loop is added: every command is a thin adapter over `WorkbenchService`.
- Phase 5 (tenth increment): the **guarded headless commands**. `cli.require_guard` is the one
  place that decides a CLI send: it needs both `--confirm` on the command and the machine-local
  guarded-operations master enable (off by default), refuses by naming what is missing before
  the command connects, and returns the `WriteAuthority` the senders record. Four adapters sit
  over the same service methods the guarded pages use: `opcua-wb-write`
  (`cli_write.py`: one value, one metadata attribute, one explicit restore or one method call,
  preview always), `opcua-wb-nodes` (`cli_nodes.py`: add or delete one node),
  `opcua-wb-file` (`cli_file.py`: unguarded `FileType` read, guarded text write) and
  `opcua-wb-sequence` (`cli_sequence.py`: `--dry-run` needs no session, a run is guarded). The
  boundary test keeps the master enable out of every `cli_*.py` but `cli.py` and requires each
  guarded command to call the guard.
- Phase 5 (ninth increment): the first **Qt-free headless commands**. `cli.py` holds the shared
  plumbing — connection flags, a password read only from `--password-env` or a terminal (never
  argv), certificate approval through `--server-certificate` or an entry of the trust store with
  no trust-on-first-use, progress on stderr, exit codes 0/1/2/130 and the versioned
  `opcua-workbench-cli` summary document — and each command is a thin adapter over the same
  `WorkbenchService` method the GUI calls: `opcua-wb-export` (bounded download; the output suffix
  chooses the `.json` snapshot, the `.csv` inventory or the `.xml` NodeSet2 document),
  `opcua-wb-read` (the Inspector's attributes with their status; exit 1 when the server refused a
  node), `opcua-wb-status` (ServerStatus/BuildInfo/OperationLimits, unstated facts named) and the
  offline `opcua-wb-compare` (never connects; 0 = no differences, 1 = differences, 2 = refused).
  `opcua/security.py` gained `known_policies()`/`policy_uri_from_label()`. The registration test
  requires every `cli_*.py` module to be a registered, documented, Qt-free entry point, and the
  boundary test forbids a CLI from building a client or a request.
- Phase 5 (eighth increment): **explicit restore**. A confirmed value write now records the value the
  node held before it: `WritePreview.restorable_text` is that value as the exact text this build
  types back (empty when it cannot be represented, so a restore is never offered for a value that
  cannot be re-typed), and `write_service.prepare_restore` types it again from the node's own
  DataType as the same `WritePreview` the one write path sends. `models/writes.py` gains
  `RestorePreview` (previous text, its origin, and the typed write);
  `WorkbenchService.restore_preview`/`restore_node_value` are the only session entry points, and
  the restore's sender delegates to `write_service.send_prepared_write` — one more confirmed write,
  never a second implementation and never automatic. The **Write & call** page shows the previous
  value after a confirmed write and offers **Preview restore** / **Restore once…**, the latter
  behind the same master enable and `operator_text.restore_confirmation` (which says nothing is
  restored automatically and the read-back is evidence), with its own audit row. A previous value
  that no longer types, or a node that became read-only, is refused; the write is one send.
- Phase 5 (seventh increment): **bounded device-file transfers** (OPC UA Part 20 `FileType`).
  `opcua/file_transfer.py` is the one path: it resolves `Open`/`Read`/`Write`/`Close` from the
  object's own Method children by browse name, prepares and sends every call through
  `write_service.prepare_call`/`send_prepared_call` (so each one is typed from the server's own
  `InputArguments`, sent once and never retried), caps the total and one chunk in `defaults.py`, and
  closes the handle in a `finally`. A **read** stores nothing on the device and needs no dialog;
  reaching the cap is reported as truncated. A **write** is previewed (`prepare_file_write`, which
  refuses empty content, an oversized file or a missing method by name), sent as
  `Open(Write|EraseExisting)` + chunked `Write`s, and reads a bounded prefix back as evidence — a
  refused or unanswered chunk leaves the file in a state reported as unknown. `models/files.py` owns
  the vocabulary (`FileOutcome` = `downloaded`/`uploaded`/`incomplete`/`refused`/`outcome_unknown`/
  `not_sent`), `WorkbenchService.read_device_file`/`file_write_preview`/`write_device_file` are the
  only session entry points, and the demo server gained a `DeviceFile` object under `DeviceConfig`
  with the four methods. The guarded **Write & call** page gains a Device file group behind the
  same master enable and its own confirmation from `operator_text.py`, with audit rows and a
  keyword-only `WriteAuthority`. `CallResult.output_payloads` carries the server's plain output
  values so a file read is not truncated display text. Architecture tests forbid a second
  `OpenFileMode` user or a file-transfer sender without an authority.
- Phase 5 (sixth increment): **metadata writes** on the one write path. `write_service.prepare_metadata_write`
  reads one attribute (`Description`, `DisplayName` or `BrowseName`) and types the new text (one
  `Write`, never retried, read back as evidence; any other attribute is refused by name), and the
  guarded **Write & call** page gains a Metadata write section behind the same default-off master
  enable and its own confirmation from `operator_text.py`, with audit rows and keyword-only
  `WriteAuthority`. Writing metadata against the demo server requires the Admin demo username;
  anonymous receives `BadUserAccessDenied`.
- Phase 5 (fifth increment): **Node management** (`models/nodes.py`, `opcua/node_management.py`,
  `gui/pages/node_page.py`, activity **Node management**, `Alt+8`). A preview reads the parent (or
  the node to delete) and its children once and refuses a duplicate browse name, an unsupported
  class/DataType or a namespace-0 delete before anything is sent. Add sends one `AddNodesItem`
  (Object via Organizes/BaseObjectType or Variable via HasComponent/BaseDataVariableType with an
  explicit NodeId and a built-in scalar DataType), reads the server-returned node back as evidence;
  delete sends one `DeleteNodesItem` with `DeleteTargetReferences=true`, says that children are not
  deleted and reports the read-back status. Both sit behind the default-off guarded-operations
  master enable, ask their own confirmation from `operator_text.py`, record audit rows and require a
  keyword-only `WriteAuthority`. The demo username is now Admin so node management is exercisable;
  anonymous stays User.
- Phase 5 (fourth increment): the **Sequences** page (`gui/pages/sequence_page.py`, one page per
  session) loads an `opcua-workbench-sequence` document, shows its declared inputs (overridable), and
  dry-runs it without a session or a send. A run sits behind the default-off guarded-operations
  master enable and its own confirmation with the texts in `operator_text.py`; it goes through
  `WorkbenchService.run_sequence`, shows every step and gate outcome, can be cancelled, and records
  its result and guard refusal as audit rows. A cancelled run says the gate release was attempted
  and that nothing was rolled back.
- Phase 5 (third increment): sequence documents (`sequence_document.py`) and the device-neutral
  runner (`opcua/sequence_runner.py`) — `${name}` inputs, `assert` preconditions, a gate of
  `on`/`off`/`verify`, steps of `call`/`delay`/`write`/`expect`, a dry run, gate release in `finally`,
  type-aware expectations, and refusals by name for anything this build cannot run.
- Phase 5 (second increment): the guarded **Write & call** page (`Alt+7`) behind the default-off
  "Allow guarded operations" master enable, per-send confirmations, audit rows, and the demo
  server's writable `Setpoint` and `AddToSetpoint` method.
- Phase 5 (first increment): the one write path (`opcua/write_service.py`, `models/writes.py`) with
  typed previews, method calls, one send, read-back evidence, a keyword-only `WriteAuthority` and
  architecture tests forbidding a second request builder or a defaulted authority.
- Phase 4 (third increment): the **Recording** editor (`gui/pages/recording_page.py`, opened from the
  Sessions page) starts and stops one recording per session, shows the live committed/dropped/batch
  counters and lists every gap row. The session's monitor and event editors feed the recording tap as
  notifications arrive, so values are stored before any GUI truncation. `RecordingStore.flush()` also
  waits for an in-flight batch, closing a race that made a store test flake under load.
- Phase 4 (second increment): `recording/tap.py` — `RecordingTap` turns monitor samples, events,
  connection transitions and audit outcomes into stored rows (values as text before truncation,
  event fields as redacted JSON, missing timestamps as NULL) and `RecordingSession` wires one store
  to one tap. No GUI action starts a recording yet.
- Phase 4 (first increment): the recording storage core (`recording/schema.py`, `records.py`,
  `store.py`) — a versioned SQLite WAL document with one writer thread, transactional batches, a
  bounded queue that drops the newest row, `committed + dropped == offered`, and a persisted `gaps`
  row for every drop. Event fields are redacted before they are stored. The format is documented in
  `docs/recording-format.md`.
- Phase 3 (ninth increment, phase complete): a **full page set per session** — Sessions, Address
  space and every tool editor (server status, export, monitor, events, condition state, history,
  checks) are created per session through `gui/pages/binding.py::bind_context` and keyed
  `session:<id>:…`; two panes can show two sessions side by side, and shutdown closes every page.
- Phase 3 (eighth increment): each session owns its **Sessions editor** (tab keyed
  `session:<id>:sessions`), so a split pane can show two connection forms; the editor keeps its own
  context when another session becomes active, and the inspection pages keep following the active
  session.
- Phase 3 (seventh increment): several sessions in one window — **File → New session** (`Ctrl+N`)
  creates and activates one, **View → Switch to the next/previous session** moves between them, and
  the Sessions page follows the active session. Creating or switching connects nothing and shutdown
  releases every session. One page set is shown at a time.
- Phase 3 (sixth increment): a **System** theme choice that follows the OS colour scheme through
  `QStyleHints.colorScheme()` (dark when the platform says nothing) and re-applies when the platform
  reports a change. `apply_theme` records both the applied palette and the setting.
- Phase 3 (fifth increment): `F6`/`Shift+F6` (`gui/focus.py`) cycle focus through the activity bar,
  the active page and the visible docks, skipping a hidden one, without touching a session. The
  activity bar, its buttons, both docks, the address space tree, the inspector table, the log list
  and every page data view now carry accessible names.
- Phase 3 (fourth increment): the Log dock's bound is named — every evicted row is counted and the
  count line reports `N older line(s) dropped (keep M)`, so a truncation is never silent. Copying now
  uses the shared table-clipboard path.
- Phase 3 (third increment): **File → Open/Save/Save-as project** (`Ctrl+O`, `Ctrl+S`) over the
  versioned, secret-free `project.py` document. A project records endpoint, start node and page; it
  carries no geometry and no credentials, and loading one fills the fields and opens the recorded
  page without discovering, connecting or sending.
- Phase 3 (second increment): the one command registry (`shortcuts.py`) — every window command
  described once, with search, a conflict report that never rebinds, and an unknown id refused by
  name. `Ctrl+Shift+P` opens the command palette (`gui/command_palette.py`), the File/View/Go/Help
  menus are built from the same actions, and `Alt+1`…`Alt+6` jump to the first six activities.
- Phase 3 (first increment): `settings_registry.py` describes every persisted `AppSettings` field
  once (key, title, kind, choices, Basic/Advanced) and refuses an unknown or managed key by name.
  The **Settings** activity is now a searchable editor over that registry with a Basic/Advanced
  toggle, read-only managed rows and per-kind widgets; the theme applies immediately and every other
  setting is read when it is next used.
- Phase 2 (tenth increment, phase complete): NodeSet2 export (`exporters/nodeset2.py`) and import
  (`exporters/nodeset2_loader.py`, DOCTYPE refused) of a snapshot, with
  `exporters.load_snapshot_file()` as the single dispatcher so the Compare activity accepts `.json`
  or `.xml` sides. **Export NodeSet2…** joins the download editor. A node class NodeSet2 cannot
  express is skipped with a comment, and the file states the observation's budget.
- Phase 2 (eighth increment): a trend view of history values (`trend.py`, `gui/trend_chart.py`) that
  extracts the single numbers of one read, counts skipped samples and falls back to row order when
  the values carry no timestamps. The History page paints it; it never queries.
- Phase 2 (ninth increment): read-only functional checks (`models/checks.py`, `opcua/checks.py`) with
  passed/failed/skipped vocabulary, and versioned `opcua-workbench-check-report` JSON/HTML reports
  (`reporting.py`, every HTML value escaped). **Checks…** on the Sessions page runs them and exports.
- Phase 2 (seventh increment): the one `HistoryRead` implementation (`models/history.py`,
  `opcua/history_service.py`) — one raw read per node with a bounded `NumValuesPerNode`, every value
  with its own status and timestamps, and an honest report for a refused window, an empty answer, a
  result that reached the bound and a continuation point (which is released, never paged silently).
- **History…** on the Address space page opens a read-only editor (node, optional time window, value
  bound, Read/Refresh). The demo server historizes a dedicated `HistoryValue` with a seeded series.
- Phase 2 (sixth increment): an on-demand condition-state read (`models/condition.py`,
  `opcua/condition_state.py`) of `AckedState`/`ConfirmedState`/`EnabledState` (with their Boolean
  `Id`) and `Retain`. Never inferred from an event, never cached, never subscribed, never written; a
  missing component reads as *not exposed* and an unreadable one names its StatusCode.
- **Condition state…** on the Address space page opens a read-only editor with Read state and
  Refresh. The demo server gains a structural `DemoAlarm` object for the read.
- Phase 2 (fifth increment): a user-started live event subscription (`models/event.py`,
  `opcua/event_session.py`) — one per session with a clamped publishing interval, queue depth and
  kept rows; a notification keeps every field the server filled in and reports an empty field as
  *not stated*. The demo server emits one severity-cycled event per second when updates are on.
- **Events…** on the Sessions page opens the **Live events** editor (notifier node, options,
  Start/Stop/Clear, bounded table, complete field list of the selected event). Notifications
  stream through a persistent runner listener.
- Phase 2 (fourth increment): a user-started live monitor (`models/monitor.py`,
  `opcua/monitor_session.py`) — one data-change subscription per session with clamped publishing/
  sampling intervals, queue size and kept rows, refused nodes kept with their StatusCode, and
  `unsubscribe`+`delete` on stop.
- **Monitor…** on the Address space page opens the **Live monitor** editor (node list, options,
  Start/Stop/Clear, bounded sample table, per-item accept/refuse line). Samples stream through a
  persistent runner listener, so they survive the start task's completion.
- Phase 2 (third increment): one-read ServerStatus/BuildInfo/OperationLimits diagnostics
  (`opcua/diagnostics.py`, `models/server_status.py`) where every field carries its StatusCode and a
  Good-with-Null answer is reported as not stated; versioned `opcua-workbench-server-status` JSON
  snapshot (`exporters/status.py`).
- **Server status…** on the Sessions page: read-only diagnostics editor with Refresh and Export
  snapshot.
- Phase 2 (second increment): offline comparison of two snapshots (`compare.py`,
  `models/comparison.py`) by namespace URI + identifier, with opt-in values/descriptions and
  references, complete counts under a capped listing, and `like_for_like` warnings for different
  roots, partial snapshots or unread facts.
- `exporters/address_space_loader.py` (the only snapshot reader) and
  `exporters/comparison.py` (versioned `opcua-workbench-comparison` JSON report).
- The **Compare** activity is now real: load two snapshots, choose the compared facts (scope always
  shown), read warnings and differences in a model-backed table, export the report.
- Phase 2 (first increment): bounded address-space download (`opcua/traversal.py`) with a clamped
  node/depth/reference budget, cancellation, and recorded cuts (`limits_hit`,
  `references_not_included`, inaccessible nodes).
- Versioned `opcua-workbench-address-space` JSON export and a CSV writer (`exporters/`), plus the
  shared batched attribute reader (`node_reader.read_snapshots`).
- **Download & export…** editor on the Address space page: budget and depth controls, opt-in value
  and description reads, progress, cancel, and JSON/CSV export.
- Phase 0: `AGENTS.md`, four scoped instruction files, seven role agents, four skills, the agent
  workflow document and a stdlib-only customization validator with a negative self-test.
- Phase 1: uv project with pinned `asyncua==2.1.0`, `PySide6==6.11.3` and `cryptography==50.0.2`.
- Pure domain: models, defaults, errors, settings, trust store, project documents, machine-local
  named layouts, secret-redacting logging bus and operator safety text.
- Protocol layer: single client factory, channel-level discovery with approved-certificate
  enforcement, bounded browse with continuation-point release, per-attribute inspector reads and a
  per-session composition root.
- GUI: activity bar, split editor grid, Inspector and Log docks with stable ids, layout
  save/restore/reset, light/dark themes, lazy model/view address-space browser and honest
  placeholders for later activities.
- Demo server with `opcua-wb-demo-server`, plus `--version` and `--self-check` flags on the GUI.
- CI workflow (ruff, mypy, validator, unit matrix 3.11–3.13, offscreen Linux suite, Windows unit)
  and the Qt runtime composite action.
- 374 unit and integration tests (279 unit, 95 integration), including the end-to-end GUI slices,
  the streaming monitor and event cases, the condition-state and history reads, the trend view, the
  functional checks, the NodeSet2 round-trip, the settings editor, the command palette, the project
  round trip, the log bound, focus cycling, the accessible names, the theme resolution, session
  creation/switching, per-session page isolation, the recording store's conservation and gaps, the
  tap's conversions, an end-to-end recording of monitor values, the replay's pause/seek/speed and
  an offline replay of a recording file, the streamed export's coverage block, the retention plan's
  reasons and confirmed deletion, the one write path's typing and read-back evidence, the guarded
  Write & call page's preview, confirmation and refusal, the sequence document's refusals and dry
  run, the runner's gate ordering and release, the Sequences page's dry run, guard, confirmation,
  cancellation and cancelled-run honesty, plus the Qt stability guard.
### Security

- Passwords and private-key passwords are memory-only, redacted in logs, and refused by every
  persisted document.
- A secure endpoint is never connected without explicitly approved certificate bytes, and never
  silently downgraded.
