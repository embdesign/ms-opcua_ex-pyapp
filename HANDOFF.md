# Task handoff — OPC UA Workbench (ms-opcua_exds-pyapp)

This file records the current state, the decisions a future change must respect, and what is still
unverified. It is not a change log.

## Goal and acceptance criteria

Build the workbench described in `PROMPT.md`. Phase 1 is done when one complete slice works against
the demo server (connect → browse → inspect → disconnect), the window shows the activity bar, an
editor grid and the Inspector/Log docks, and every gate is green.

## Current status (2026-12-11)

Phase 0 and Phase 1 are complete and uncommitted on branch `devel_ds`.

- 79 tests pass (68 unit, 11 integration) in ~12 s; ruff and mypy are clean; the customization
  validator exits 0.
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
| `uv run mypy` | Success, 13 source files |
| `uv run pytest tests/unit -q` | 68 passed |
| `QT_QPA_PLATFORM=offscreen uv run pytest -q` | 79 passed |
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

1. Phase 2: bounded address-space download, exporters, comparison, diagnostics, monitoring, events,
   condition state, history, trends, reports — following the module map in `PLAN.md`.
2. Add the certificate-approval flow before claiming any secure workflow.
3. Keep the layering tests growing with every new pure module.

## How to resume

```bash
uv sync
uv run pytest -q
uv run opcua-workbench
```

If `uv run` fails with "Failed to spawn", run `uv sync --reinstall` (stale console-script shebang).
