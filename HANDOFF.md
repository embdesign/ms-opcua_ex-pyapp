# Task handoff — OPC UA Workbench (ms-opcua_exds-pyapp)

This file records the current state, the decisions a future change must respect, and what is still
unverified. It is not a change log.

## Goal and acceptance criteria

Build the workbench described in `PROMPT.md`. Phase 1 is done when one complete slice works against
the demo server (connect → browse → inspect → disconnect), the window shows the activity bar, an
editor grid and the Inspector/Log docks, and every gate is green.

## Current status (2026-12-15)

Phase 0, Phase 1 and **Phase 2 are complete** (bounded download + JSON/CSV export; offline snapshot
comparison with a JSON report; ServerStatus diagnostics; a user-started live monitor and event
subscription; condition-state and bounded raw history reads; a trend view; read-only functional
checks with versioned JSON/HTML reports; NodeSet2 export/import). **Phase 3 is complete** (settings
registry and searchable editor, command registry with palette, projects, bounded Log dock,
focus/accessibility, system theme, switchable sessions, a full page set per session; native
multi-monitor behaviour is the only untested item). **Phase 4 is complete**: the `recording/`
storage core, the tap, the Recording editor, the replay (pause/seek/speed, file only), the streamed
JSON/CSV export with its coverage block and the Recordings library with its confirmed retention
plan are in place (`docs/recording-format.md`). **Phase 5 has started**: the one write path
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
name. File transfers, explicit restore, the Qt-free CLIs and the remaining guarded surfaces are
next.

- 416 tests pass (305 unit, 111 integration); ruff and mypy are clean; the customization validator
  exits 0.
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
- **Honest placeholders**: activities whose phase has not landed show `operator_text.not_built_notice`.
- **Demo server quiet by default**: asyncua logs thousands of INFO lines while loading the standard
  address space, which fills a caller's pipe and blocks startup.

## Verification evidence

| Command | Result |
|---|---|
| `uv run ruff check src tests scripts` | All checks passed |
| `uv run mypy` | Success, 35 source files |
| `uv run pytest tests/unit -q` | 305 passed |
| `QT_QPA_PLATFORM=offscreen uv run pytest -q` | 416 passed |
| `python3 scripts/validate_customizations.py` | customizations ok |
| `uv run opcua-workbench --version` | `0.1.0` |
| `QT_QPA_PLATFORM=offscreen uv run opcua-workbench --self-check` | exit 0 |

## Known issues and review findings

- Secure connections have no approval dialog yet: `ConnectionSettings.validate` and
  `WorkbenchService._check_certificate` refuse an unapproved endpoint, which is the intended
  Phase 1 behaviour but not a usable secure workflow.
- The Session page keeps one `SessionContext`; the manager holds a list, but the UI does not offer
  a second session until Phase 3.
- `LayoutDocument.editor_state` stores only the active activity; open editors and split proportions
  are not restored yet.
- Only Linux was executed. Windows-only paths (Qt platform integration, certificate stores) are
  untested by definition.
- The demo `DeviceConfig` object is a plain object with properties; it is not yet a `FileType`
  instance (that belongs to the file-transfer phase).

## Next actions

1. Phase 5 remaining: explicit restore, bounded FileType transfers and the Qt-free headless CLIs over
   the same services.
2. Add the certificate-approval flow before claiming any secure workflow.
3. Keep the layering tests growing with every new pure module.

Node-management limits this build states: only Object (Organizes/BaseObjectType) and Variable
(HasComponent/BaseDataVariableType, read/write access, one built-in scalar DataType) can be added;
an explicit requested NodeId is required (asyncua generates a namespace-0 id for a null request);
a namespace-0 node is never deleted, and a delete does not cascade to children. The demo
`demo`/`demo-pass` username is Admin so node management and metadata writes are exercisable;
anonymous stays User (one metadata `Write` is refused per item with `BadUserAccessDenied`).
Metadata writes cover Description, DisplayName and BrowseName only; DataType/ValueRank/access
levels and WriteMask are not writable from this build.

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
