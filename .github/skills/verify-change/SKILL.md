---
name: verify-change
description: "Verify a completed change in the OPC UA Workbench before review. Use after implementing, when a gate is red, or before declaring work done. Runs the right gate set for the touched paths and collects the evidence instead of asserting success."
---

# Verify a change

Prove a change with the project's own gates. Read [the gate map](./references/gate-map.md)
to pick the right commands for the paths you touched.

## When to use

- An implementation increment is finished and needs objective evidence it works.
- A gate is red and needs to be localized before fixing.
- Before handing work to the Reviewer.

## Procedure

1. Identify the touched paths and choose the gate set from the gate map.
2. Run the narrow test first (the module or the single test), then the wider gate.
3. For protocol changes, also run the layer-boundary tests and confirm the
   `docs/api-verification.md` entry for every asyncua API used.
4. For UI changes, run the offscreen GUI test module and confirm the shutdown path
   exits 0 (no interpreter abort).
5. For persistence or recording changes, run the round-trip, process-kill and
   secret-sentinel tests named in the testing instruction file.
6. Record each command with its result. A gate you did not run is a gate that failed.

## Output

A gate report: command, scope, pass/fail with counts, and the exact next action for
anything red.
