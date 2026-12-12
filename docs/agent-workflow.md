# Agent workflow

The workbench is built by a small set of roles with non-overlapping authority. The pipeline is
**Planner → Implementation/Specialist → Tests → Review → Release**. Each stage produces evidence for
the next one; no stage silently skips a gate.

## Roles

| Role | Agent file | Authority |
|---|---|---|
| Planner | `.github/agents/planner.agent.md` | read-only; produces the plan |
| Implementer | `.github/agents/implementer.agent.md` | edits code for an agreed increment |
| Protocol engineer | `.github/agents/protocol-engineer.agent.md` | owns `opcua/`, `writes/`, verified API facts |
| Workbench engineer | `.github/agents/workbench-engineer.agent.md` | owns `gui/`, layouts, threading |
| Test engineer | `.github/agents/test-engineer.agent.md` | owns `tests/`, boundary tests |
| Reviewer | `.github/agents/reviewer.agent.md` | read-only audit |
| Release engineer | `.github/agents/release-engineer.agent.md` | version, bundles, checklist; stops before publish |

Reusable procedures live in `.github/skills/`: `plan-feature`, `verify-change`, `review-safety`,
`release-check`. Scoped rules live in `.github/instructions/` and are applied by path.
`AGENTS.md` is the always-on contract.

## Stages

1. **Plan.** Use `plan-feature`. The plan names increments, each ending at a green gate, plus the
   decisions only the operator can make.
2. **Implement.** Use `implementer`, or the specialist for the touched layer. One increment at a
   time; the increment's test is written with it.
3. **Test.** Use `test-engineer` and `verify-change`. Evidence is a command, an exit code and a
   result; "should work" is not evidence.
4. **Review.** Use `review-safety` and `reviewer`. Blocking findings return the work to stage 2.
5. **Release.** Use `release-check`. It ends at the authorization gate.

## Human authorization gates

| Action | Authorization required |
|---|---|
| Editing the Explorer or DCP projects | never allowed (read-only reference) |
| Reading the sibling `ms-opcua_exqn-pyapp` clone | never allowed (independent run) |
| Commit, tag, push, release | explicit, in writing |
| Any operation against real lab or production equipment | explicit, per target |
| Changing a dependency pin, a format version or a safety semantic | explicit |

## Customization validation

After touching any file under `.github/` or `AGENTS.md`, run:

`python3 scripts/validate_customizations.py`

It must exit 0. The validator checks frontmatter shape, skill folder/name agreement, tool names,
referenced repository paths, markdown links and command prefixes; `--self-test` proves it reports a
known-bad file. Do not silence a finding by editing the validator — fix the file or add a justified
entry to `scripts/customization_allowlist.json`.
