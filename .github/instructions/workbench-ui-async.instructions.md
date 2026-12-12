---
description: "Rules for the workbench UI: activity bar, editor grid, docks, layouts, settings editor, command palette, themes, model/view tables and trees, and the asyncio/Qt threading model. Use when writing or reviewing PySide6 widgets, dock panels, layout persistence, shortcuts, or anything touching the async runner."
applyTo: "src/opcua_workbench/gui/**"
---

# Workbench UI and async behaviour

## Threading

- Only `gui/async_runner.py` imports asyncio in the GUI. Widgets never `await` and never touch an
  asyncio object. Results arrive as plain dataclasses through queued signals.
- Blocking file work (documents, exports, layout writes) goes through `AsyncRunner.submit_call()`,
  never a widget slot.
- A page caches the connection facts it needs from a signal; it does not read service state from the
  GUI thread.

## Shell contract

- `gui/shell.py` is a shell: activity bar, editor grid, docks, menus, status bar, shutdown. Session
  state lives in `gui/session_manager.py` / `gui/session_context.py`; page behaviour lives in
  `gui/pages/`. Do not grow the shell into a feature module.
- Every dock is registered in `gui/dock_registry.py` with a stable id and a human name; layout
  persistence and Reset layout work on those ids only. Unknown ids are ignored on load.
- Activity bar entries map to pages through `gui/activity.py`. An activity whose phase has not
  landed shows an explicit "not built in this version" notice — never inert controls that look
  functional.

## Honesty and ergonomics

- A page that acts on a selection places a selection marker next to its target field once it has a
  target field of its own; the marker is visible only while that field differs from the browser
  selection, so a stale target is never silent.
- Advanced controls collapse into an `OptionsRow` whose toggle names every non-default value it is
  hiding. A collapsed row must never shape a request silently.
- One copy path for tables and trees: `gui/table_clipboard.py`. Do not call the clipboard directly.
- High-volume views use model/view (`QAbstractItemModel`), lazy child loading and
  `setUniformRowHeights(True)`. Never build thousands of `QTreeWidgetItem`s.
- The GUI thread never performs blocking I/O; a long operation is cancellable and reports its
  outcome in the status line.

## Persistence

- Layouts are machine-local and named; `layouts.py` validates ids, recovers from corrupt state and
  keeps a `.bak`. Projects never carry geometry.
- Hiding a panel or switching layouts must not connect, disconnect, subscribe or record.
