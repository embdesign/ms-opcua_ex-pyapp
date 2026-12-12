---
description: "Rules for tests and CI: unit versus integration split, fixtures, demo servers, headless Qt, architecture boundary tests and workflow gates. Use when writing or reviewing tests, conftest fixtures, CI workflows, or when a change needs coverage."
applyTo: "tests/**,.github/workflows/**,scripts/**"
---

# Testing and CI

## Split

- `tests/unit` is network-free and Qt-free. It must stay fast; a test that needs a demo server or a
  `QApplication` belongs in `tests/integration`.
- `tests/integration` sets `QT_QPA_PLATFORM=offscreen` before importing PySide6, uses the
  module-scoped `qapp` fixture, and starts demo servers as subprocesses.
- Every test that touches settings, layouts or projects uses the redirected `XDG_CONFIG_HOME` /
  `APPDATA`; no test may write to the real profile.
- A demo server started by a test is stopped in `finally`.

## Conventions

- Tests are plain functions. Dataclasses named `Test*` are not collected because
  `python_classes = ["*Suite"]`.
- No test asserts an implementation detail that the contract does not promise; assert the observable
  outcome (a status line, a document key, a signal payload).
- New behaviour gets at least one test that fails without the change. A regression test names the
  defect it prevents in its docstring.
- Architecture tests are part of the contract: boundary rules live in
  `tests/unit/test_layer_boundaries.py` and may only be extended, never loosened.

## Gates

- `uv run ruff check src tests scripts`, `uv run mypy`, `python3 scripts/validate_customizations.py`.
- `uv run pytest tests/unit -q` before the full suite; the full suite runs offscreen.
- CI keeps `ubuntu-22.04` (glibc floor, matches the bundle base) and `windows-latest`; the Linux job
  installs the Qt runtime libraries before running the GUI tests.
- A red gate is fixed, never waived. If a test is flaky, find the race; do not add a sleep.

## Secret sentinels

Any test that writes settings, logs, projects or (later) recordings asserts that a planted secret
sentinel does not appear in the produced files.
