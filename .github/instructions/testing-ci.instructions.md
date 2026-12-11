---
description: "Rules for tests and CI: unit vs integration split, fixtures, demo servers, headless Qt, architecture boundary tests, workflow gates. Use when writing or reviewing tests, conftest fixtures, CI workflows, or when a change needs test coverage."
applyTo: ["tests/**", ".github/workflows/**", ".github/actions/**", "scripts/**"]
---

# Testing and CI

## Split and speed

- `tests/unit/` is network-free, Qt-free and fast — it is the matrix job on Python
  3.11–3.13. Anything that starts a demo server or a widget belongs in
  `tests/integration/`.
- Integration tests start in-process or subprocess demo servers on free loopback
  ports; no Docker, no sudo, no real hardware. GUI tests run headless with
  `QT_QPA_PLATFORM=offscreen`, set before PySide6 is first imported.
- The module-scoped `qapp` fixture must close and `deleteLater()` every top-level
  widget and pump `processEvents()` on teardown — that cleanup prevents a
  PySide6 interpreter-exit abort. Do not remove it.
- Always stop a started demo server in `finally`. Never leave a subprocess behind.

## Architecture tests are first-class

- `tests/unit/test_layer_boundaries.py` enforces the invariants from `AGENTS.md` by AST
  walk and subprocess import probe: pure modules import neither asyncua nor Qt; only
  `session_setup.py` constructs a `Client`; only `async_runner.py` imports `asyncio` in
  the GUI; only the owning module calls `write_value`/`call_method`/`add_nodes`/
  `delete_nodes`/`history_update`/`OpenFileMode`; every sender keeps a keyword-only
  `authorization` with no default.
- When an invariant legitimately needs an exception, add it to the documented allowlist
  in that test with a comment — never by loosening the rule itself.
- Registration tests assert every CLI module has a `[project.scripts]` entry, every
  entry point resolves to a callable `main(argv)`, and every command is named in
  `README.md` and `AGENTS.md`. A version test asserts the package version equals the
  installed distribution metadata.

## Behaviour the suite must prove

- The vertical slice runs against the local demo server and shuts down cleanly.
- Project loading and offline replay cause **no device activity** — assert no client is
  constructed and no socket is opened.
- Hiding a panel changes no connection, subscription or recording state.
- Recording survives a process kill: committed batches recover, no partial transactions;
  backpressure, disk-full and shutdown failures produce explicit partial/gap states.
- Secret sentinels never appear in databases, WAL files, exports or logs.
- Layouts survive a second-window round-trip and recover from invalid state.

## CI gates

- Every push and pull request runs: ruff, the pure-module mypy gate, the customization
  validator, the unit matrix, and the full Linux integration suite (with the Qt runtime
  libs installed via the composite action). Windows runs the unit suite.
- Keep the mypy gate limited to the modules that import neither asyncua nor Qt; widening
  it is a deliberate change, not a cleanup.
- Packaging workflows build and smoke-test bundles only; they never publish. Release
  happens on a `v*` tag and requires explicit operator authorization.
