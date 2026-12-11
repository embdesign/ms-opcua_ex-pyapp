---
description: "Rules for the workbench UI: docking, editor grid, activity bar, layouts, settings editor, command palette, themes, and the asyncio/Qt threading model. Use when writing or reviewing PySide6 widgets, dock panels, layout persistence, shortcuts, or anything that touches the async runner."
applyTo: ["src/opcua_workbench/gui/**"]
---

# Workbench UI, docking, settings, and async behaviour

## Threading — the non-negotiable rule

- The GUI thread never performs I/O and never `await`s. All OPC UA work runs on the
  single asyncio loop owned by `gui/async_runner.py`; results arrive as plain
  dataclasses through queued signals. Only that module imports `asyncio` inside `gui/`.
- Submit coroutines as a **zero-argument factory**, cancel through
  `loop.call_soon_threadsafe` (never `run_coroutine_threadsafe`), and run blocking file
  work with `submit_call()` so a widget slot never touches the disk.
- A late result after `shutdown()` must be dropped: keep the `_closed` guard from the
  tab runtime and never touch a widget from the loop thread directly.
- Shutdown order is fixed: shut down the window, disconnect each session inside the
  loop, stop the runner, then `close()` / `deleteLater()` / `processEvents()` before
  Python finalizes. PySide6 aborts the process in GC when live widgets survive
  finalization — do not remove these steps.

## Layout is a contract

- Panels are `QDockWidget`s registered in one dock registry; the central area is the
  editor grid controller. A panel's visibility is **presentation only**: hiding a panel
  never connects, disconnects, subscribes or stops recording. A test asserts this.
- Layout state is machine-local (named layouts, Reset layout, migration, corrupt-state
  recovery) and never travels inside a portable project file. Restoring an invalid or
  corrupt layout falls back to the default layout and says so — it never crashes.
- The activity bar switches workflow context; it never starts device traffic by itself.
- Workflow-local advanced controls (an options row) must **name every hidden
  non-default value** in their collapsed label. A collapsed row can never shape a
  request silently, and a hidden filter must be named in the status line of the action
  it affects.
- A page that acts on a node shows a selection marker while its target field differs
  from the current browser selection; a stale target is never silent.

## Settings, palette, themes

- Every setting lives once in the settings registry with a key, type, default, and
  Basic/Advanced classification. The searchable editor renders the registry; widgets do
  not invent their own keys.
- Commands and shortcuts go through the command registry; the palette and the menus
  consume it. Shortcut conflicts are reported, not silently overwritten.
- Light, dark and system themes are two stylesheets plus a palette, applied from one
  place. Colour literals live in the theme module only.

## Honesty in the UI

- Status text states what actually happened: partial downloads, dropped rows, missing
  refresh events and unknown outcomes are named, not smoothed over.
- Tables copy through the single clipboard path; never call the clipboard API with
  hand-built TSV in a tab, and never add a second copy shortcut.
- High-volume views use model/view classes, bounded row counts, and say what was
  dropped. Redraws are coalesced, never driven by the notification rate.
