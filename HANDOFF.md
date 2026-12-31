# Task handoff — OPC UA Workbench (ms-opcua_exds-pyapp)

This file records the current state, the decisions a future change must respect, and what is still
unverified. It is not a change log.

## Goal and acceptance criteria

Build the workbench described in `PROMPT.md`. Phase 1 is done when one complete slice works against
the demo server (connect → browse → inspect → disconnect), the window shows the activity bar, an
editor grid and the Inspector/Log docks, and every gate is green.

## Current status (2026-12-31)

Phase 0, Phase 1 and **Phase 2 are complete** (bounded download + JSON/CSV export; offline snapshot
comparison with a JSON report; ServerStatus diagnostics; a user-started live monitor and event
subscription; condition-state and bounded raw history reads; a trend view; read-only functional
checks with versioned JSON/HTML reports; NodeSet2 export/import). **Phase 3 is complete** (settings
registry and searchable editor, command registry with palette, projects, bounded Log dock,
focus/accessibility, system theme, switchable sessions, a full page set per session; native
multi-monitor behaviour is the only untested item). **Phase 4 is complete**: the `recording/`
storage core, the tap, the Recording editor, the replay (pause/seek/speed, file only), the streamed
JSON/CSV export with its coverage block and the Recordings library with its confirmed retention
plan are in place (`docs/recording-format.md`); a write failure (a full disk, a disk error) stops the
writer with a named reason instead of letting the thread die silently, counts the unwritten rows as
dropped (so `committed + dropped == offered` still holds), keeps the batches committed before it
and never hangs `close()`, and the Recording editor reports it and stops claiming to record; while a
recording runs, the Sessions page notes `connected`/`disconnected` into it. **Phase 5 has started**:
the one write path
(`opcua/write_service.py`) types a value from the node, previews it, sends once and reads it back,
behind a keyword-only `WriteAuthority`; the guarded **Write & call** page (`Alt+7`) sits behind the
default-off "Allow guarded operations" master enable; sequences have a pure document
(`sequence_document.py`, with a dry run), a device-neutral runner (`opcua/sequence_runner.py`) with
gate release in `finally`, and a per-session **Sequences** page (`gui/pages/sequence_page.py`) that
loads, dry-runs and confirmed-runs a document with a cancel control. **Node management** has its own
guarded page (`gui/pages/node_page.py`, activity `nodes`, `Alt+8`) and single path
(`opcua/node_management.py`, `models/nodes.py`): previewed add of one Object/Variable with an
explicit NodeId and built-in scalar DataType, previewed delete of one node (children are not
deleted; namespace 0 is refused), one confirmed send, read-back evidence and keyword-only
`WriteAuthority`. **Metadata writes** extend the one write path (`prepare_metadata_write` /
`send_prepared_metadata_write`) and the **Write & call** page: one `Description`, `DisplayName` or
`BrowseName` per confirmed send, typed, read back as evidence; other attributes are refused by
name. **Device-file transfers** (`opcua/file_transfer.py`, `models/files.py`) read and write one
OPC UA `FileType` object through a bounded sequence of `Open`/`Read`/`Write`/`Close` calls, each
prepared and sent through the one write path from the object's own `InputArguments`: a read stores
nothing on the device (unguarded, truncated at the cap), a write is previewed, confirmed, sent once
chunk by chunk with `Write|EraseExisting`, closed in a `finally` and read back as a bounded prefix
(evidence, never proof). **Explicit restore** is the value a confirmed write replaced:
`WritePreview.restorable_text` keeps it as text this build types back, `prepare_restore` types it
again as the same preview the one write path sends, and the Write & call page offers it behind its
own preview, confirmation and audit row — never automatically. **The first Qt-free headless
commands** are in (`cli.py` plumbing + one `cli_*.py` adapter per command: `opcua-wb-export`,
`opcua-wb-read`, `opcua-wb-status`, the offline `opcua-wb-compare` and the guarded
`opcua-wb-write`/`nodes`/`file`/`sequence`, each behind `--confirm` and the master enable),
and the read-only/live twins (`opcua-wb-check`, `opcua-wb-conditions`, `opcua-wb-history`,
`opcua-wb-monitor`, `opcua-wb-events`). **A secure connection** is one explicit decision on the
Sessions page: selecting a discovered secure endpoint shows its policy, mode and the advertised
fingerprint, the new pure `certificates.py` describes the advertised certificate (subject, issuer,
serial, validity, SHA-256) and `gui/certificate_dialog.py` asks about exactly that fingerprint with
**Refuse** as the default; an approval stores `(fingerprint, subject, PEM)` in the machine's trust
store and connects with those bytes, an already trusted fingerprint connects without asking, and a
refusal, an unreadable certificate or an endpoint advertising none connects nothing. **Phase 6 has
started**: `packaging/` holds three PyInstaller specs (`opcua-workbench` windowed, `opcua-wb-export`
and `opcua-wb-compare` console and Qt-free) with their launchers and `packaging/README.md`,
`.github/actions/build-bundles` builds every spec with a pinned PyInstaller and zips one archive per
bundle, `.github/actions/smoke-bundles` checks the version, the help text, the offline comparison
of the committed samples and the windowed `--self-check`, and `package.yml`/`release.yml` build both
platforms (the release job guards the tag against the `pyproject.toml` version before attaching the
archives). The remaining Phase 6 work is the operator's native platform checks and the tagged
release itself.

- 600 tests pass (440 unit, 160 integration); ruff and mypy are clean; the customization validator
  exits 0.
- All three bundles were built and smoke-tested on this Linux host with PyInstaller 6.22.3: the
  console bundles report `0.1.0`, the frozen `opcua-wb-export` downloaded 60 nodes from a demo
  server, the frozen `opcua-wb-compare` compared both sample files offline (exit 0) and the
  windowed bundle exited 0 through `--self-check` with a temporary profile.
- `uv run opcua-workbench --version` prints `0.1.0`.
- `QT_QPA_PLATFORM=offscreen uv run opcua-workbench --self-check` starts and exits cleanly.
- The demo server is started by the GUI tests as a subprocess; in-process demo fixtures are used by
  service-level tests.

## Decisions and rationale

- **Clean-room**: the implementation was written from the PROMPT and the verified asyncua/PySide6
  behaviour; the Explorer was read only for proven patterns, and the sibling `ms-opcua_exqn-pyapp`
  run was not read at all.
- **Native docking** (`QMainWindow` + `QDockWidget` + `saveState`) instead of a third-party docking
  library: no binary dependency, and the layout registry already isolates geometry by dock id.
- **Model/view browser from day one**: Python-side lazy loading with an epoch guard; no
  `QTreeWidget` churn (the documented PySide6 6.12 hazard) and no Phase 3 rewrite.
- **One client factory and one composition root** (`opcua/client_factory.py`, `opcua/service.py`).
- **One async bridge** (`gui/async_runner.py`); the GUI imports no asyncua and no asyncio elsewhere.
- **Layouts are machine-local** (`layouts.py`), projects are portable (`project.py`); neither carries
  credentials, and loading either causes no device activity.
- **No placeholder pages**: every activity in `gui/activity.py` has a real page; an unknown
  activity id is a `KeyError`, and no activity spec carries a delivery-phase name (those strings
  were operator-visible through the activity-button tooltips and accessible names).
- **Demo server quiet by default**: asyncua logs thousands of INFO lines while loading the standard
  address space, which fills a caller's pipe and blocks startup.

## Verification evidence

| Command | Result |
|---|---|
| `uv run ruff check src tests scripts` | All checks passed |
| `uv run mypy` | Success, 37 source files |
| `uv run pytest tests/unit -q` | 440 passed |
| `QT_QPA_PLATFORM=offscreen uv run pytest -q` | 600 passed |
| `uv run python scripts/generate_example_snapshot.py` | 169 nodes, complete |
| `uv run --with pyinstaller==6.22.3 pyinstaller ... packaging/*.spec` | 195 MB / 43 MB / 43 MB |
| bundled `--version`, `--help`, offline compare, `--self-check` | all exit 0, version `0.1.0` |
| `python3 scripts/validate_customizations.py` | customizations ok |
| `uv run opcua-workbench --version` | `0.1.0` |
| `QT_QPA_PLATFORM=offscreen uv run opcua-workbench --self-check` | exit 0 |

## Known issues and review findings

- Secure connections are approved per certificate, not per endpoint: an approval is one
  trust-store entry, and a different certificate for the same endpoint is asked about again (by
  design). asyncua validates no chain and no revocation, so the approved fingerprint is the only
  trust decision; ECC policies are not offered because asyncua 2.1.0 has no policy class for them,
  and the GUI has no trust-store editor (the approval on the Sessions page is the writer; the
  settings page shows the summary only).
- A named layout records the dock state, the window geometry and the active activity only; the
  open editors and the split proportions of the editor grid are not restored yet, and no layout
  records which session sits in which pane.
- Only Linux was executed. Windows-only paths (Qt platform integration, certificate stores) are
  untested by definition.
- The demo `DeviceFile` object (under `DeviceConfig`) is a plain Object with `Open`/`Read`/`Write`/
  `Close` methods over one byte buffer, not an instance of the standard `BaseFileType`: asyncua
  ships no helper that instantiates it, and the client resolves the methods by browse name either
  way.

## Release check (2026-12-31)

Run against this working tree with `.github/skills/release-check`. **Nothing was committed, tagged,
pushed or published: awaiting operator authorization.**

| Step | Command | Exit | Result |
|---|---|---|---|
| Gates | `uv run ruff check src tests scripts` | 0 | All checks passed |
| Gates | `uv run mypy` | 0 | Success, 37 source files |
| Gates | `python3 scripts/validate_customizations.py` | 0 | customizations ok |
| Gates | `uv run pytest tests/unit -q` | 0 | 440 passed |
| Gates | `QT_QPA_PLATFORM=offscreen uv run pytest -q` | 0 | 600 passed (160 integration) |
| Version | `uv run opcua-workbench --version` | 0 | `0.1.0` (matches `pyproject.toml`; `tests/unit/test_version.py` passes) |
| Documents | CHANGELOG | — | dated `[0.1.0] - 2026-12-31` section added |
| Formats | recording/project/comparison/sequence/CLI documents | — | unchanged this session; loaders still refuse a newer version |
| Bundles | three `packaging/*.spec` built with PyInstaller 6.22.3 | 0 | 195 MB / 43 MB / 43 MB |
| Artifacts | smoke commands of `.github/actions/smoke-bundles` | 0 | versions `0.1.0`, both offline comparisons, windowed `--self-check` |

Findings fixed while running it: the activity-button tooltips and accessible names carried a
`(Phase N)` string (now the activity title; `ActivitySpec.phase`, `NotBuiltPage` and
`operator_text.not_built_notice` removed), and `GUARDED_SURFACE_NOTE` claimed the headless write
commands were “not built yet” (it now names them).

Proposed release: version `0.1.0`, tag `v0.1.0`. Known limitations at this point are the ones
listed below: only Linux was executed, the bundles are unsigned, the native Windows/desktop checks
are the operator's, and the demo server and most headless commands are not bundled.

## Next actions

1. Phase 5 is complete: the guarded pages, every headless command (read-only, live and guarded)
   and the secure connection with its explicit certificate approval exist. Phase 6 has its bundles,
   CI workflows, the packaging contract test and a **release check** (see *Release check*): what
   remains is the operator's manual native checks (docking, rendering, certificate approval,
   recording, shutdown on Windows and a desktop Linux) and the tagged release, which needs
   explicit operator authorization.
2. Keep a secure connection's approval one decision per certificate: never add a
   trust-on-first-use path, and never let a CA anchor or CRL entry authorise a connection.
3. Keep the layering tests growing with every new pure module, and extend
   `tests/unit/test_packaging.py` whenever a bundle, an action or a workflow changes.

Node-management limits this build states: only Object (Organizes/BaseObjectType) and Variable
(HasComponent/BaseDataVariableType, read/write access, one built-in scalar DataType) can be added;
an explicit requested NodeId is required (asyncua generates a namespace-0 id for a null request);
a namespace-0 node is never deleted, and a delete does not cascade to children. The demo
`demo`/`demo-pass` username is Admin so node management and metadata writes are exercisable;
anonymous stays User (one metadata `Write` is refused per item with `BadUserAccessDenied`).
Metadata writes cover Description, DisplayName and BrowseName only; DataType/ValueRank/access
levels and WriteMask are not writable from this build.

Device-file limits this build states: the total of one transfer is capped at
`MAX_FILE_TRANSFER_BYTES` (1 MiB) and one chunk at `MAX_FILE_CHUNK_BYTES` (64 KiB), both in
`defaults.py`; the read-back compares at most `MAX_FILE_READ_BACK_BYTES` (4 KiB) and reports the
prefix only as evidence. There is no resume, no retry and no undo: a refused or unanswered chunk
leaves the file in a state this client reports as unknown. `Open` uses `Write|EraseExisting`, so a
shorter file cannot leave its old tail behind. A `FileType` method is a method call, not an
attribute write, so the demo allows it for anonymous sessions too; the guard is the client-side
master enable and confirmation. asyncua publishes no `BaseFileType` instance helper, so the demo
`DeviceFile` is a plain Object with the four methods (documented in `docs/api-verification.md`).

Restore limits this build states: the previous value is what a preview **read** (`current_text`
for people, `restorable_text` for typing), so it is only offered when that value can be typed back
(a built-in scalar, or an array as its JSON list) and it never invents an "original" value. It is
kept in memory by the Write & call page for that session only — not in a project or a recording —
and the candidate is cleared after a restore. A restore is one ordinary write: a refusal from the
server, a declined confirmation or a value that no longer types leaves the node exactly as it was
(and nothing is retried).

Bundle limits this build states: only `opcua-workbench`, `opcua-wb-export` and `opcua-wb-compare`
are bundled; the demo server and every other headless command run from a `uv` checkout. PyInstaller
cannot cross-compile, so a Windows `.exe` is built on Windows only, and the Linux bundle is built on
`ubuntu-22.04` (glibc 2.35 floor) and still needs the distribution's GL/EGL and X11 client
libraries at run time. The builds are unsigned. The sample snapshots in `examples/` are bounded
observations from the demo server: the NodeSet2 side carries no download summary, so a file side is
never `complete`.

## Known issues and review findings (Phase 2)

- A full-tree download against the demo server reads the attributes of every discovered node, so a
  20 000-node budget on a large tree is slow; a per-level or per-subtree progress estimate would
  help. The budget and the progress line already make the work visible.
- Comparison is snapshot-only: both sides must be exported first. The GUI does not offer a live
  download side yet.
- The comparison report is JSON only; an HTML report belongs with the reporting increment.
- Server status is a single observation: no history, no subscription to ServerStatus changes, and
  no Server activity (it opens from Sessions).
- The live monitor is one data-change subscription per session with no recording: its samples are
  only rows in the table, so they are gone when the editor is cleared or the monitor stops. The
  status-change notifications are logged, not shown as rows, and nothing subscribes to events.
- The live event subscription shows notifications only: there is no stored-event history read and
  no ConditionRefresh, and event rows are not recorded. The demo server is the only event emitter
  exercised, so a server that never emits shows an empty table by design.
- Condition state is one read per request: there is no transition history and no automatic
  acknowledgement. The demo `DemoAlarm` is a structural stand-in (standard component names and
  Boolean `Id` properties), not an instantiated `ConditionType`, and it exposes no
  `ConfirmedState` on purpose so the *not exposed* rendering is exercised.
- History is raw values only: no aggregates, no modified-history read and no paging. A server that
  clips at `NumValuesPerNode` without a continuation point is reported as bounded/unknown, and the
  asyncua demo server answers `Good` + empty for a node without history, so the page says "nothing
  in this request" rather than "no history". The history read returns values newest first when
  unbounded and oldest first for a bounded window (server behaviour, not re-sorted). The demo seeds
  its own `DemoHistoryStorage` because the subscription-backed storage coalesces bursts.
- The trend chart plots one read only: no live monitor chart, no zoom, no aggregation. A value that
  is not a single number is counted as skipped, never coerced.
- The functional checks are a fixed read-only list with no per-check selection and no write checks;
  the report writers are deliberately dumb (they serialise the run they are given).
- NodeSet2 export writes the model the snapshot holds: no `<Value>` elements (a typed value writer
  would have to guess a Variant type), no type hierarchies for unknown classes (skipped with a
  comment) and no endpoint. NodeSet2 import restores nodes, classes, browse names,
  DataType/ValueRank, descriptions and references; it does not restore values or an endpoint, and
  it records that a NodeSet2 document names no download root.
- The GUI cancel path (runner.cancel → `cancelled` signal → "partial snapshot discarded") is wired
  but only the cooperative `should_stop` path is covered by a test; the async bridge's own cancel
  path is tested separately in `tests/integration/test_async_runner.py`.
- Export writes the whole document in memory; streaming export belongs with the recording phase.
- Explorer snapshot formats are not imported; only this application's own documents load.

## How to resume

```bash
uv sync
uv run pytest -q
uv run opcua-workbench
```

If `uv run` fails with "Failed to spawn", run `uv sync --reinstall` (stale console-script shebang).
