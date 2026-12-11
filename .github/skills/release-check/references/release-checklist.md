# Release checklist

Complete in order. The release engineer stops after section 4; publishing is the
operator's action.

## 1. Gates

- [ ] `uv run ruff check src tests scripts` — clean.
- [ ] `uv run mypy` — clean over the pure-module file list.
- [ ] `python3 scripts/validate_customizations.py` — exit 0.
- [ ] `uv run pytest tests/unit -q -n auto --dist loadscope` — green on 3.11, 3.12,
      3.13 (CI matrix evidence).
- [ ] `uv run pytest -q -n auto --dist loadscope` — full Linux suite green (offscreen
      GUI + demo servers).
- [ ] Windows unit job green in CI.
- [ ] Architecture tests green; any allowlist entry added since the last release has a
      written reason.

## 2. Version and changelog

- [ ] Version bumped in `pyproject.toml` only; `uv sync` re-resolves; installed
      metadata agrees (`tests/unit/test_version.py`).
- [ ] `CHANGELOG.md` has a dated heading with user-facing entries.
- [ ] `README.md` and `AGENTS.md` name every entry point and current command.

## 3. Bundles

- [ ] Each `packaging/*.spec` builds on Linux and Windows (CI evidence).
- [ ] Console artifacts: `--version` prints the new version; `--help` exits 0;
      offline workflows run against `examples/` fixtures.
- [ ] GUI artifact starts offscreen and stays up for the smoke window; `ldd` shows no
      missing libraries.
- [ ] Pins unchanged (`PySide6`, `asyncua`, `cryptography`).

## 4. Manual native checks (record done / skipped + reason)

- [ ] Docking: float, tabify, split, hide, Reset layout on both platforms.
- [ ] Rendering: light, dark and system themes; high-DPI; multi-monitor.
- [ ] Certificate: review dialog, trust store, secure connect to the demo server.
- [ ] Recording: start/stop, kill -9 mid-run, reopen and replay; gap evidence visible.
- [ ] Shutdown: window close and Quit exit 0 (no interpreter abort) on both platforms.

## 5. Hand-off (operator)

- [ ] Readiness report delivered with "ready to tag / not ready".
- [ ] Operator authorizes the `v*` tag explicitly; the tag/push/publish is performed
      by the operator or by an explicitly authorized release run.
