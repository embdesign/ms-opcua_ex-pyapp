---
name: plan-feature
description: "Turn a feature request or a PROMPT.md phase into an executable plan for the OPC UA Workbench. Use when asked to plan a feature, phase, refactor or migration before coding. Produces increments that each end in a green gate, with files, invariants and verification commands."
---

# Plan a feature

Produce a plan the implementer can execute without guessing. Read
[the checklist](./references/checklist.md) before writing the plan.

## When to use

- A `PROMPT.md` phase or a user feature request needs to become executable work.
- A refactor or format migration needs its steps and risks written down first.

## Procedure

1. Read `AGENTS.md`, `PROMPT.md`, and the `.github/instructions/` file matching the
   paths the change will touch.
2. List the files that exist today versus the files the change needs; never assume a
   file exists — check.
3. Split the work into the smallest increments that each end in a green gate
   (`uv run ruff check src tests scripts`, `uv run mypy`, the relevant pytest
   selection, `python3 scripts/validate_customizations.py`).
4. For each increment record: goal, files, the `AGENTS.md` invariant it must not
   break, and the test that proves it.
5. Mark every step that needs operator authorization (commit, tag, live hardware).
6. Hand the plan to the Planner agent for critique when the change crosses layers
   (protocol + UI + persistence).

## Output

A numbered increment list with goal / files / invariant / verification per increment,
followed by the acceptance criteria taken from `PROMPT.md`.
