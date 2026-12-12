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

## 2. Module map

```
src/opcua_workbench/
  app.py                    GUI entry (lazy Qt import)
  defaults.py  errors.py  config.py  project.py  layouts.py
  logging_setup.py  operator_text.py
  models/                   common discovery graph sessions layout space
  opcua/                    client_factory node_reader security service traversal ua_names
  exporters/                address_space (versioned JSON + CSV)
  gui/                      app async_runner theme activity dock_registry editor_grid
                            shell session_manager session_context browser_model
                            inspector log_dock tab_notice table_clipboard
  gui/pages/                sessions address_space export settings not_built
  demo/                     demo_server
```

## 3. Verification (2026-12-11)

| Gate | Result |
|---|---|
| `uv run ruff check src tests scripts` | clean |
| `uv run mypy` | clean (13 files) |
| `uv run pytest tests/unit -q` | 80 passed |
| `QT_QPA_PLATFORM=offscreen uv run pytest -q` | 100 passed |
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
- Comparison, diagnostics, monitoring, events, condition state, history, trends and reports are not
  built yet.
- No bundles, no Windows verification (the code is platform-neutral but only Linux was executed).

## 5. Next phases

- **Phase 2**: bounded download, JSON/CSV/NodeSet2 export/import, comparison, diagnostics, live
  monitoring, events, condition state, history, trends, reports.
- **Phase 3**: layout migration/corrupt recovery, command palette, searchable settings, system
  theme, model/view tables and logs, accessibility, side-by-side sessions.
- **Phase 4**: SQLite WAL recording, drop-newest backpressure with gap evidence, offline replay.
- **Phase 5**: guarded writes/calls, sequences, Qt-free CLIs, architecture tests.
- **Phase 6**: full gates, Windows tests, bundles, release workflow, native checks.
