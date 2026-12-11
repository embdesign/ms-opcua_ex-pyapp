# Gate map

Pick the gate set by the paths the change touched. All commands run from the
repository root. Commands marked *planned* exist once Phase 1 lands.

| Touched path | Minimum gates |
|---|---|
| `src/opcua_workbench/models/**`, `exporters/**`, pure top-level modules | `uv run pytest tests/unit -q` · `uv run mypy` · `uv run ruff check src tests scripts` |
| `src/opcua_workbench/opcua/**`, `session.py` | layer-boundary tests · the matching `tests/integration/` module against the demo server · `uv run ruff check src tests scripts` |
| `src/opcua_workbench/gui/**` | the matching offscreen GUI test module · shutdown-exit-0 check · `uv run ruff check src tests scripts` |
| `src/opcua_workbench/recording/**` | round-trip, process-kill, backpressure and secret-sentinel tests |
| `tests/**` | the changed module runs green twice (flake check) · full `tests/unit` |
| `.github/**` (agents, instructions, skills) | `python3 scripts/validate_customizations.py` |
| `pyproject.toml`, `uv.lock`, entry points | `uv run pytest tests/unit/test_cli_registration.py tests/unit/test_version.py -q` |
| `.github/workflows/**`, `.github/actions/**` | actionlint-style review by the Reviewer; workflows themselves run on push |
| `docs/**`, `README.md`, `AGENTS.md`, `CHANGELOG.md` | `python3 scripts/validate_customizations.py` (stale-reference check) |

## Full-suite gates (before review hand-off)

```bash
uv run ruff check src tests scripts
uv run mypy
uv run pytest tests/unit -q -n auto --dist loadscope
uv run pytest -q -n auto --dist loadscope
python3 scripts/validate_customizations.py
```

## Notes

- A gate you did not run is a gate that failed: record each command with its result.
- If `uv run pytest` fails with "Failed to spawn", run `uv sync --reinstall`.
- Never mark a red gate as expected; localize and fix, or escalate to the Reviewer.
