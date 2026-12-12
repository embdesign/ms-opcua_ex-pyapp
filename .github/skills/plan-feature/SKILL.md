---
name: plan-feature
description: "Turn a feature request or a PROMPT.md phase into an executable plan for the OPC UA Workbench. Use when asked to plan a feature, phase, refactor or migration before coding. Produces increments that each end in a green gate, with files, invariants and verification commands."
---

# Plan a feature or phase

## Inputs

- The request, or the phase section of `PROMPT.md`.
- `AGENTS.md` (invariants), `docs/agent-workflow.md` (roles), current tree state.

## Steps

1. **Read the contract.** Quote the acceptance criteria of the phase you are planning.
2. **Inspect, do not assume.** List what exists, what is a stub and what is only documented. A plan
   that assumes a module exists is a plan that will be rewritten.
3. **Find the single paths.** Name the existing seam each increment must use (client factory, async
   bridge, operator text, clipboard helper, recording writer). An increment that adds a parallel
   path is rejected.
4. **Slice by gate.** Each increment must end with: lint clean, types clean, focused tests green,
   validator clean (when customizations changed). If an increment cannot end green, split it.
5. **Order by dependency, then risk.** Put the invariant-carrying work (models, formats, safety
   semantics) before the surfaces that consume it.
6. **Name the decisions** only the operator can make (pins, format version, dialog semantics) and
   ask them explicitly.
7. **Write the plan down** with: goal, decisions, increments (files + verification), out of scope,
   risks.

## Exit criteria

- Every increment lists files (existing or new), the protected invariant and the exact commands.
- No command is invented; all appear in `AGENTS.md`.
- The plan states what will *not* be done in this pass.
