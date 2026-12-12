---
name: verify-change
description: "Verify a completed change in the OPC UA Workbench before review. Use after implementing, when a gate is red, or before declaring work done. Runs the right gate set for the touched paths and collects the evidence instead of asserting success."
---

# Verify a change

## Steps

1. **Classify the touched paths** and pick the gate set:
   - pure modules / formats: ruff, mypy, unit suite, focused document tests;
   - `opcua/**` or `writes/**`: ruff, mypy, unit suite, focused integration test against the demo
     server;
   - `gui/**`: ruff, offscreen integration tests, `test_gui_smoke`, `test_pyside_stability`;
   - `.github/**` or `AGENTS.md`: `python3 scripts/validate_customizations.py`.
2. **Run the gates**, capturing the actual tail of each command. Do not report a gate you did not
   run.
3. **Compare against the contract.** For the changed behaviour, name the test that fails without the
   change. If none exists, the change is not verified.
4. **Check side effects.** No secret sentinel in written files; no writes to the real profile; no
   device activity caused by project/layout operations.
5. **Report** the commands, their exit status and the residual risk. State explicitly what was not
   covered (Windows-only paths, live hardware).

## Rules

- Never "verify" by reading code alone.
- Never fix a red gate by skipping, xfail-ing or loosening a test; fix the cause.
- If a gate is flaky, reproduce it, identify the race and make it deterministic before re-running.

## Exit criteria

A short evidence block: command → exit code → one-line result, plus residual risk.
