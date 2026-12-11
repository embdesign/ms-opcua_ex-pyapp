---
name: release-check
description: "Run the pre-release checklist for the OPC UA Workbench. Use when a phase is complete and a tagged release is being prepared. Verifies gates, version metadata, changelog, bundles and artifact smoke tests, and stops before any tag or publish without operator authorization."
---

# Release check

Prepare a release and stop before publishing. Read [the release checklist](./references/release-checklist.md)
and complete it in order.

## When to use

- A phase is complete and the operator has asked to prepare a release.
- Before creating a `v*` tag (the tag itself is the operator's action).

## Procedure

1. Confirm every gate is green: ruff, the pure-module mypy gate, the customization
   validator, the full test suite, the architecture tests.
2. Bump the version in `pyproject.toml` only, re-sync, and confirm the installed
   distribution metadata agrees (`tests/unit/test_version.py`).
3. Update `CHANGELOG.md` under a dated heading with user-facing entries.
4. Build the bundles from `packaging/` and run the artifact smoke tests; collect the
   command outputs as evidence.
5. List the manual native checks (docking, rendering, certificate, recording,
   shutdown) as done or explicitly skipped with a reason.
6. Produce the readiness report and stop. Do not commit, tag, push or publish.

## Output

A release readiness report with gate results, version evidence, artifact smoke-test
results, outstanding manual checks, and an explicit "ready to tag / not ready"
statement. No tag is created here.
