---
name: release-check
description: "Run the pre-release checklist for the OPC UA Workbench. Use when a phase is complete and a tagged release is being prepared. Verifies gates, version metadata, changelog, bundles and artifact smoke tests, and stops before any tag or publish without operator authorization."
---

# Release check

## Steps

1. **Gates** — `uv run ruff check src tests scripts`, `uv run mypy`,
   `python3 scripts/validate_customizations.py`, `uv run pytest tests/unit -q`, then the full
   offscreen suite. All must be green in the same tree state you intend to release.
2. **Version** — bump only `pyproject.toml`, `uv sync`, and confirm the version test reports the same
   value from distribution metadata.
3. **Documents** — `CHANGELOG.md` has a dated entry; `README.md`, `PLAN.md` and `AGENTS.md` state the
   real capability, test counts and status; no phase number appears in operator-visible text.
4. **Formats** — every changed document format has a version bump and a loader that refuses a newer
   version; old files still load.
5. **Bundles** — build each `packaging/*.spec` on its native OS; run `--version`, `--help` and one
   offline smoke operation per artifact; record sizes.
6. **Authority** — present the evidence and ask for written authorization. Do not commit, tag, push
   or publish before it arrives.

## Exit criteria

A checklist with command, exit code and result; the proposed version/tag; known limitations; and an
explicit "awaiting operator authorization" state.
