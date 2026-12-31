# AGENTS.md — working rules for this repository

Scope: this repository (distribution `opcua-workbench`, package `opcua_workbench`). Read this
before changing code. Record only facts verified in this tree.

The product contract and delivery phases live in `PROMPT.md`. The agent workflow (roles, skills,
validation) lives in `docs/agent-workflow.md`. The reference project `ms-opcua-pyapp` (OPC UA
Explorer, a sibling checkout next to this repository) is **read-only**: copy proven patterns from
it, never import it, never edit it. The DCP project is likewise untouched. The sibling clone
`ms-opcua_exqn-pyapp` is a separate, independent run and is **not read at all**.

## Project facts

- Python `>=3.11,<3.14`; managed with **uv** + `pyproject.toml` (hatchling, `src/` layout).
- Runtime pins: `asyncua==2.1.0`, `PySide6==6.11.3` (6.12.0 aborts the process after a few
  thousand `QTreeWidgetItem` rows — do not upgrade without the stability test), and
  `cryptography==50.0.2`. Recording uses the stdlib `sqlite3` module (WAL mode, Phase 4).
- Platforms: Windows 10/11 x64 and mainstream Linux x64. No macOS support promised.
- Entry points: GUI `opcua-workbench` (`app.py:main` → `gui/app.py:main`), demo server
  `opcua-wb-demo-server` (`demo/demo_server.py:main`) and the Qt-free headless commands that have
  landed so far (`opcua-wb-export`, `opcua-wb-read`, `opcua-wb-status`, `opcua-wb-check`,
  `opcua-wb-conditions`, `opcua-wb-history`, `opcua-wb-compare`, `opcua-wb-monitor`,
  `opcua-wb-events`, `opcua-wb-write`, `opcua-wb-nodes`, `opcua-wb-file`, `opcua-wb-sequence`);
  `tests/unit/test_cli_registration.py` keeps every `cli_*.py` module, entry point and doc mention
  in step. A device-changing command needs `--confirm` **and** the master enable through
  `cli.require_guard`.
  The version is read from installed distribution metadata, so `pyproject.toml` + `uv sync` is the
  only place to bump it.
- Status: **Phase 5 in progress (verified 2026-12-15)** — Phases 1–4 are complete. Phase 5 has six
  increments: the one write path (`opcua/write_service.py` with `models/writes.py` — values,
  metadata attributes `Description`/`DisplayName`/`BrowseName` and method calls, preview, one send,
  read-back evidence, keyword-only `WriteAuthority`); the guarded **Write & call** page
  (`gui/pages/write_page.py`, activity `write`, `Alt+7`) behind the default-off
  `AppSettings.guarded_operations_enabled` master enable; sequences — a pure document
  (`sequence_document.py`: `${name}` inputs, `assert` preconditions, a gate of `on`/`off`/`verify`,
  steps of `call`/`delay`/`write`/`expect`, a dry run, and a named refusal for anything this build
  cannot run) plus a device-neutral runner (`opcua/sequence_runner.py`) that releases the gate in
  `finally`, sends every change through the one write path and refuses a second concurrent run; the
  **Sequences** page (`gui/pages/sequence_page.py`, one page per session) that loads a document,
  dry-runs it, and runs it behind the same master enable, its own confirmation and a cancel control;
  **node management** (`models/nodes.py`, `opcua/node_management.py`, `gui/pages/node_page.py`,
  activity `nodes`, `Alt+8`) — previewed add (Object/Variable with an explicit NodeId and built-in
  scalar DataType) and delete (one node, never its children; namespace 0 refused), one confirmed
  send, read-back evidence, keyword-only `WriteAuthority`; metadata writes (the same Write &
  call page previews, confirms and sends one `Description`/`DisplayName`/`BrowseName` write with
  read-back evidence); and bounded device-file transfers (OPC UA Part 20 `FileType` —
  `models/files.py`, `opcua/file_transfer.py`, the Write & call page's Device file group; a read
  stores nothing and is unguarded, a write is guarded, sent once chunk by chunk, closed in a
  `finally` and reads a bounded prefix back). Architecture tests cover the one request builders
  and the absence of a defaulted authority, and forbid a second `OpenFileMode` user. An explicit
  restore of the value a confirmed write replaced is offered on the same page as its own previewed,
  confirmed single write (`models.RestorePreview`, `write_service.prepare_restore`), never
  automatically.
  `certificates.py` (pure: describes the certificate bytes an endpoint advertised — subject,
  issuer, serial, validity, SHA-256 — and never decides trust) and the Sessions page's one
  approval decision: selecting a discovered secure endpoint shows its policy, mode and advertised
  fingerprint; an already trusted fingerprint connects with the advertised bytes, a new one is
  shown in `gui/certificate_dialog.py` (subject, issuer, serial, validity, SHA-256; **Refuse** is
  the default button) and an approval stores `(fingerprint, subject, PEM)` in the machine's trust
  store before connecting; a refusal, an unreadable certificate, a mismatched advertised
  fingerprint or an endpoint advertising none connects nothing. `opcua-wb-demo-server` accepts
  `--certificate FILE --private-key FILE` so a secure demo can be started.
  **Phase 6 has started**: `packaging/` holds three PyInstaller specs (`opcua-workbench` windowed,
  `opcua-wb-export` and `opcua-wb-compare` console and Qt-free) with their launchers and
  `packaging/README.md`; `.github/actions/build-bundles` builds every spec with a pinned PyInstaller
  (`6.22.3`, all through `uv run --with` so `uv.lock` stays untouched) and zips one archive per
  bundle, `.github/actions/smoke-bundles` checks the reported version against `pyproject.toml`, the
  help text, the offline comparison of the committed `examples/` samples and the windowed
  `--self-check`; `package.yml` uploads the archives, `release.yml` guards the `v*` tag against the
  `pyproject.toml` version and attaches them to a GitHub Release. `tests/unit/test_packaging.py`
  pins that contract. Still missing: the operator's native platform checks and the tagged release.
  440 unit and 160 integration tests pass, ruff and mypy are clean and the customization validator
  exits 0. Phase 5 is complete; Phase 6 is in progress. Do not advertise a later phase as done
  before its gates are green.

## Commands (verified)

```bash
python3 scripts/validate_customizations.py    # customization validation (stdlib only)
uv sync                                       # create .venv + dev group
uv lock                                       # refresh uv.lock
uv run pytest                                 # full suite (offscreen Qt, demo servers)
uv run pytest tests/unit -q                   # fast network-free/Qt-free subset
uv run ruff check src tests scripts           # lint gate
uv run mypy                                   # typing gate for the pure modules
uv run opcua-workbench                        # launch the GUI
uv run opcua-workbench --version              # print the version without opening a window
QT_QPA_PLATFORM=offscreen uv run opcua-workbench --self-check   # start and exit through shutdown
uv run opcua-wb-demo-server                   # local demo server on a free port
uv run python scripts/generate_example_snapshot.py   # regenerate examples/demo-address-space.json + demo-nodeset2.xml
uv run --with pyinstaller==6.22.3 pyinstaller --noconfirm --clean --distpath dist/pyinstaller --workpath build/pyinstaller packaging/opcua-wb-compare.spec   # build one bundle (repeat per spec)
uv run opcua-wb-demo-server --certificate server.pem --private-key server-key.pem   # secure demo (key must end in .pem)
uv run opcua-wb-export --help                 # headless bounded download + JSON/CSV/NodeSet2
uv run opcua-wb-read --help                   # headless attribute read (Qt-free)
uv run opcua-wb-status --help                 # headless ServerStatus/diagnostics read
uv run opcua-wb-compare --help                # offline comparison of two snapshot files
uv run opcua-wb-check --help                  # headless read-only checks + report
uv run opcua-wb-conditions --help             # headless condition state read (read-only)
uv run opcua-wb-history --help                # headless raw history read of one node
uv run opcua-wb-monitor --help                # headless live data-change subscription
uv run opcua-wb-events --help                 # headless live event subscription
uv run opcua-wb-write --help                  # guarded single write/call/restore (needs --confirm)
uv run opcua-wb-nodes --help                  # guarded add/delete of one node (needs --confirm)
uv run opcua-wb-file --help                   # device-file read, guarded write (needs --confirm)
uv run opcua-wb-sequence --help               # sequence dry run, guarded run (needs --confirm)
```

- `tests/conftest.py` redirects `XDG_CONFIG_HOME`/`APPDATA` to a temp directory and
  `tests/integration/conftest.py` sets `QT_QPA_PLATFORM=offscreen` before PySide6 is imported.
  Never write to the real user profile from a test.
- GUI integration tests start the demo server as a **subprocess** (`tests/integration/gui_support.py`)
  because the async runner owns its own event loop; the in-process `demo_model` fixture belongs to
  service-level tests.
- CI mirrors the Explorer: ruff + mypy + customization validation in one job, the unit suite on a
  Python 3.11–3.13 matrix, the full Linux suite with the Qt runtime libraries installed, and the
  unit suite on Windows. `package.yml`/`release.yml` build the PyInstaller bundles on
  `ubuntu-22.04` (glibc 2.35 floor) and `windows-latest` through the two composite actions and run
  the same smoke test; PyInstaller cannot cross-compile, so a Windows bundle is built on Windows
  only. A new bundle needs a spec, a launcher, a smoke line in `.github/actions/smoke-bundles` and
  the matching entry in `tests/unit/test_packaging.py`.

## Architecture constraints — do not break

- **Layering.** `models/`, `config.py`, `defaults.py`, `project.py`, `layouts.py`, `errors.py`,
  `logging_setup.py`, `operator_text.py`, `exporters/`, `compare.py` import neither `asyncua` nor
  Qt, and so does `certificates.py` (it describes a certificate; it never decides trust). `tests/unit/test_layer_boundaries.py` enforces this in subprocesses; extend its module list
  when adding a pure module.
- **One comparison path.** `compare.py` compares two snapshots offline by namespace URI +
  identifier; it never reads, connects or mutates. `exporters/address_space_loader.py` is the only
  reader of a saved JSON snapshot, `exporters/nodeset2_loader.py` the only NodeSet2 reader, and
  `exporters/__init__.py::load_snapshot_file` the single dispatcher for "open a snapshot file"
  (`.json` or `.xml`, anything else refused). `exporters/comparison.py` is the only comparison
  writer. A scope mismatch (different roots, unread values, partial snapshot) is a warning and
  clears `like_for_like`, never a difference row.
- **One download path.** `opcua/traversal.py` is the only bounded address-space walk: it records the
  node/depth/reference budget, every cut (`limits_hit`, `references_not_included`), refused nodes and
  cancellation. `exporters/` only serialises the snapshot it is given; it never reads a server.
- **One client factory.** Only `opcua/client_factory.py` constructs an `asyncua.Client`; one
  instance per session. Session-less lookups use a short-lived client inside that module and close
  it again.
- **One subscription path.** `opcua/monitor_session.py` (`LiveMonitor`) is the only place that calls
  `create_subscription`/`subscribe_data_change`, and `opcua/event_session.py` (`LiveEvents`) the
  only place that calls `subscribe_events`; `tests/unit/test_layer_boundaries.py` enforces both.
  A subscription is user-started, bounded and passive: it never polls, never retries, never writes,
  and its notifications arrive as plain `models.MonitorSample`/`models.EventRecord` objects on the
  asyncio thread. The pages must keep the runner listener alive after the start task completes
  (`runner.listen`, not `on_progress`) and remove it on stop, error and shutdown, so a notification
  can never reach a dead widget.
- **Condition state is read, never tracked.** `opcua/condition_state.py` browses the standard
  condition components (`AckedState`/`ConfirmedState`/`EnabledState` and their Boolean `Id`, plus
  `Retain`) and reads them once per request. It never infers a state from an event, never caches,
  never subscribes and never writes; a component the node does not expose reads as *not exposed*,
  never as `False`. `tests/unit/test_layer_boundaries.py` enforces the read-only rule.
- **One history path.** `opcua/history_service.py` is the only `HistoryRead` implementation: one
  request per node, a bounded `NumValuesPerNode`, and a result that reports its StatusCode, its
  values and whether the server still holds more. A refused window or an empty answer is reported,
  never turned into "the node has no history"; a continuation point is reported and released, never
  paged silently.
- **One settings contract.** `settings_registry.py` (pure) describes every persisted `AppSettings`
  field once (key, title, kind, choices, Basic/Advanced); the Settings page renders that registry and
  never invents a key. `tests/unit/test_settings_registry.py` fails when a field and its description
  drift apart, and a *managed* key (recent endpoints, profiles, last activity/layout/project) is
  read-only there because only the code that owns it may change it. A rejected value names itself
  and nothing is written.
- **One command path.** `shortcuts.py` (pure) owns the command registry (`standard_registry()`);
  the menus, the key bindings and the command palette (`gui/command_palette.py`) all read it, and
  `WorkbenchWindow.run_command` is the single dispatcher. `conflicts()` reports a shared chord and
  never rebinds or drops a command; the shipped keymap must stay conflict-free
  (`tests/unit/test_shortcuts.py`). A widget never invents a key binding.
- **Projects hold intent, never geometry.** `project.py` (pure) owns the versioned document
  (`format`/`version`, secret-free by construction, atomic save, newer versions refused).
  `WorkbenchWindow.project_state`/`save_project`/`open_project` are the only window entry points and
  the File menu's commands are registry commands. Loading a project fills the endpoint and start-node
  fields and opens the recorded activity — it never discovers, connects, subscribes or sends.
- **A bounded view names its bound.** The Log dock keeps `DEFAULT_LOG_KEEP_ROWS` entries in a
  `QAbstractListModel`; `dropped` counts every evicted row and the count line says
  "*N* older line(s) dropped (keep M)". A dropped row is never silent, and copying goes through
  `gui/table_clipboard.py`, never `QGuiApplication.clipboard()` in a widget.
- **One focus path.** `gui/focus.py` walks the visible regions (activity bar, active page, visible
  docks) for `F6`/`Shift+F6`; a hidden dock is skipped, and the cycle only moves focus — it never
  connects, subscribes or sends. The activity buttons, both docks and the main data views carry a
  non-empty `accessibleName`; a new region or view gets one in the same change
  (`tests/integration/test_gui_focus.py`).
- **Themes change colour only.** `defaults.THEMES` is the only list of theme values;
  `gui/theme.py::resolve_mode` turns `system` into the concrete dark/light palette from
  `QStyleHints.colorScheme()` (dark when the platform states nothing) and `apply_theme` records both
  the applied palette (`workbench_theme`) and the setting (`workbench_theme_setting`). No behaviour,
  layout or text may depend on a theme.
- **Sessions are created and switched in one place.** `SessionManager` owns the list;
  `WorkbenchWindow.new_session`/`cycle_session` (commands `file.new_session`, `view.next_session`,
  `view.previous_session`) are the only window paths, and `SessionsPage.set_context` is how the page
  follows the active session. Creating or switching a session performs **no device activity**, and
  `manager.shutdown()` releases every session. One visible page set remains: pages read
  `manager.active`. Session-bound pages (`SESSION_BOUND_PAGES` plus every tool editor) are created
  per session through `_session_pages`, keyed `session:<id>:<activity>` / `session:<id>:tool:<kind>`,
  and are bound with `gui/pages/binding.py::bind_context(page, manager, context)`; those pages are
  never rebound when the active session changes, and `window._pages` always aliases the active
  session's instances. `shutdown()` closes every session's pages.
- **Trends are views, never queries.** `trend.py` (pure) extracts the single numbers from a
  `HistoryResult` it is given, counts what it skipped (arrays, structures, unparsable text) and sets
  `time_based` only when every point has a timestamp; `gui/trend_chart.py` only paints that series.
  It never reads, subscribes, interpolates or resamples.
- **Checks are read-only and reports are dumb writers.** `opcua/checks.py` runs the fixed read-only
  check list (`env.*`, `protocol.*`) once per press: a refused read is *failed* with its
  StatusCode, a missing prerequisite is *skipped* with its reason, and nothing is written or
  retried. `reporting.py` (pure) serialises the `CheckRun` it is given as a versioned
  `opcua-workbench-check-report` JSON or HTML document and escapes every HTML value.
- **One composition root.** `opcua/service.py` (`WorkbenchService`) is the only place that wires a
  session's client, readers and caches together. GUI pages and the Qt-free `opcua-wb-*` CLIs
  (`cli.py` plumbing + one `cli_*.py` module per command) must not rebuild that wiring: a command
  calls a `WorkbenchService` method and prints or writes what it returns, and `cli*.py` modules
  never construct a client, build a request or import Qt (`tests/unit/test_layer_boundaries.py`).
- **One guarded surface** (Phase 5). The **Write & call** page (`gui/pages/write_page.py`) is the only
  page that sends a write or a method call. Previews (`write_preview`/`call_preview`) always work and
  send nothing; the send buttons follow `AppSettings.guarded_operations_enabled` (default off) through
  `refresh_master_enable()`, a programmatic send while it is off refuses and records a
  `guarded-operation`/`skipped` audit row, and every send asks for its own confirmation with the texts
  in `operator_text.py`. A new guarded surface must follow the same three layers. Node management has
  its own guarded page (`gui/pages/node_page.py`, activity `nodes`) and its own single path
  (`opcua/node_management.py` with `models/nodes.py`): one previewed `AddNodesItem` or
  `DeleteNodesItem`, a keyword-only `WriteAuthority`, one send, read-back evidence; the Sequences page
  follows the same enable, confirmation and audit rules.
- **One async bridge.** Only `gui/async_runner.py` bridges asyncio and Qt. Widgets never `await`;
  all OPC UA work runs on the single worker loop and results arrive as plain dataclasses through
  queued signals. Blocking file work goes through `submit_call()`.
- **Geometry: layout is machine-local, projects are portable.** Dock/editor layout state and
  settings persist per machine (`layouts.py`, `AppSettings`) and are never written into a project
  file. Loading a project or a recording causes **no device activity** — no connect, no subscribe,
  no send. Hiding a panel never connects, disconnects, subscribes or stops recording.
- **One write path** (Phase 5). Only `opcua/write_service.py` parses and sends values, method calls
  and metadata writes; every sender requires a keyword-only `models.WriteAuthority` (no default, and
  its source may not be empty). `prepare_write()` types the text from the node's own built-in DataType
  (a JSON list for an array node) and reports a `problem` instead of guessing; `send_prepared_write()`
  sends one `Write` for the Value attribute, never retries and reads the value back as evidence.
  `prepare_metadata_write()`/`send_prepared_metadata_write()` do the same for `Description`,
  `DisplayName` or `BrowseName` (one `Write`, read back as evidence; other attributes are refused).
  `models/writes.py` owns the vocabulary (`WriteOutcome` = `written`/`refused`/`outcome_unknown`/
  `not_sent`), `WorkbenchService.write_preview`/`write_node_value`/`metadata_write_preview`/
  `write_node_metadata` are the only session entry points, and `tests/unit/test_layer_boundaries.py`
  forbids a second place that builds a write request or a sender whose authority has a default.
- **One node-management path** (Phase 5). Only `opcua/node_management.py` builds an `AddNodesItem`
  or `DeleteNodesItem`; both senders take a keyword-only `models.WriteAuthority` (no default), send
  one item once, never retry and report the server StatusCode plus read-back evidence. A preview
  reads the parent/node and its children first and refuses a problem (duplicate browse name,
  unsupported class/DataType, namespace-0 delete). `models/nodes.py` owns the vocabulary
  (`NodeOutcome` = `created`/`deleted`/`refused`/`outcome_unknown`/`not_sent`),
  `WorkbenchService.node_add_preview`/`add_node`/`node_delete_preview`/`delete_node` are the only
  session entry points, and `tests/unit/test_layer_boundaries.py` forbids a second request builder
  or a defaulted authority.
- **One device-file path** (Phase 5). Only `opcua/file_transfer.py` resolves `FileType` methods
  (`Open`/`Read`/`Write`/`Close` from the object's own Method children by browse name) and runs a
  transfer; every call goes through `write_service.prepare_call`/`send_prepared_call` (typed from
  the server's own `InputArguments`, one send, no retry) and `Close` runs in a `finally`. The total,
  one chunk and the read-back prefix are capped in `defaults.py`; reaching the cap is reported as
  truncated and a write's read-back is a bounded prefix reported as evidence. `models/files.py` owns
  the vocabulary (`FileOutcome` = `downloaded`/`uploaded`/`incomplete`/`refused`/`outcome_unknown`/
  `not_sent`), `WorkbenchService.read_device_file`/`file_write_preview`/`write_device_file` are the
  only session entry points, and the boundary tests forbid a second `OpenFileMode` user (the demo
  server excepted) or a sender without a defaultless `WriteAuthority`. A read stores nothing and
  needs no dialog; a write is guarded on the Write & call page.
- **One recording writer** (Phase 4). `recording/` owns the SQLite WAL database: one writer thread,
  transactional batches, bounded drop-newest backpressure with persisted gap evidence, and a write
  failure that **stops the writer with a named reason** (`StoreStats.failed`/`failure`) instead of
  killing the thread: the unwritten rows count as dropped (`committed + dropped == offered` holds),
  `flush()` is `False`, `close()` never hangs, and nothing is retried. Only `recording/tap.py`
  turns a domain object into a row, and the GUI reaches a recording only through `RecordingPage` (one per session) whose tap the monitor and event editors feed — and through the
  Sessions page's tap provider, which notes `connected`/`disconnected` into the running recording; a page never opens
  the database itself — reading goes through `recording/query.py`, which opens with
  `schema.open_readonly()` (`mode=ro`, creates nothing) so a file that is not a recording is refused
  as it is. Replay is `recording/replay.py` (`ReplayController`): pull-based, clock-free, bounded in
  rows and speed. Export is `recording/export.py`: streamed through `query.iter_value_rows()`, and
  its coverage block (source identity, sessions, nodes, span, written vs source rows, gaps,
  truncation) is written **before** the rows, so a half-read file can never look complete. Replay,
  export and offline analysis never construct a client and never contact a server. Retention is
  `recording/retention.py`: off by default, a pure plan (one decision and reason per file), and
  `apply_retention(plan, authorized_by=...)` deletes only the planned files after the confirmation
  text in `operator_text.py`; a file that is not a recording is never planned for removal.
- **One certificate approval.** Only the Sessions page (`gui/pages/sessions_page.py`) decides a
  GUI approval and is the one writer of a trust-store entry; `gui/certificate_dialog.py` only shows
  the summary and asks, with **Refuse** as the default button, and `certificates.py` only describes
  bytes. An endpoint's advertised certificate is accepted because its own SHA-256 fingerprint is
  already trusted or was approved in that dialog — never because it was seen, never because a CA
  anchor or CRL entry exists, and a different certificate for the same endpoint is asked about
  again. `tests/unit/test_layer_boundaries.py` pins that single place, and the texts
  (`certificate_approval_text`, `certificate_unreadable_text`, `certificate_not_advertised_text`)
  live in `operator_text.py`.
- **Honesty rules.** A timeout is `outcome_unknown`, never "failed" or "absent". An
  acknowledgement is never proof of persistence. Partial, inaccessible or differently scoped data
  is warned about explicitly. Safety-relevant operator text lives in `operator_text.py`, not in
  widgets. A page that acts on a selection shows the selection drift explicitly, and any hidden
  non-default option names itself (`gui/tab_notice.py::OptionsRow`).
- **Credentials are memory-only.** Passwords and private-key passwords are never persisted, never
  logged (the redaction filter is eager), and refused by `config.assert_no_secrets`. Every password
  is registered with `logging_setup.register_secret` when it is read (`cli.read_secret`) and every
  secret an attempt uses is registered again in `client_factory.open_session`; a console command
  attaches the same `logging_setup.redaction_filter()` to its stderr handler
  (`tests/unit/test_secret_sentinels.py` sweeps the recording database, its WAL, the exports and
  the saved log for sentinels).
- Verified protocol facts live only in `docs/api-verification.md` and the constants/defaults
  modules. Never invent an asyncua API or wire value — verify it against the installed package and
  record it there first.

## Conventions

- Tests are plain functions. `python_classes = ["*Suite"]` exists so domain dataclasses named
  `Test*` are not collected. `tests/unit` stays network-free and fast; anything starting a demo
  server or a Qt application belongs in `tests/integration`.
- Test IDs, when a namespace is introduced, are functional (`env.*`, `parser.*`, `protocol.*`,
  `write.*`); never delivery-phase numbering.
- Operator-visible text (window title, badges, report headers) carries the version and capability,
  not a phase number.
- Public behaviour changes update, in the same change: `README.md`, `PLAN.md`, `CHANGELOG.md`, the
  relevant `docs/`, and the tests.
- New versioned documents carry `format` + `version`; unknown newer versions are refused with a
  "written by a newer build" error; loaders filter unknown keys.
- After touching any customization file, run `python3 scripts/validate_customizations.py` and keep
  it at exit 0. Never loosen the validator to silence a finding; fix the file or add a deliberate
  allowlist entry with a reason.

## Pitfalls

- Do not commit, tag, push or release without explicit operator authorization; check `git status`
  first and make backups before bulk edits.
- `uv run <script>` can fail with "Failed to spawn … No such file or directory" when `.venv/bin/`
  scripts keep a foreign shebang after the folder was moved; fix with `uv sync --reinstall`.
- Windows-only paths (certificate stores, Qt platform integration) cannot be executed on this
  Linux host; only monkeypatched unit tests cover them.
- PySide6 is pinned: an upgrade must keep `tests/integration/test_pyside_stability.py` green and
  must not reintroduce `QTreeWidgetItem` churn (the browser uses a `QAbstractItemModel` on purpose).
- Qt compresses some layouts below their minimum when a page does not fit; put a page in a
  `QScrollArea` rather than shrinking rows, and remember that `QScrollArea.sizeHint()` is tiny.
- Do not log passwords, private-key passwords, certificate bytes or trust decisions.

