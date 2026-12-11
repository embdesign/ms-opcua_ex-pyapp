# Agent workflow

This repository is built with a small set of role-based agents and reusable skills.
The workflow is deliberately manual and sequential: each stage hands off to the next
with evidence, and nothing commits, tags or releases without explicit operator
authorization.

```mermaid
flowchart LR
    A[Planner] --> B[Implementer or Specialist]
    B --> C[Test Engineer]
    C --> D[Reviewer]
    D --> E[Release Engineer]
    E -->|operator authorization| F[Tag / publish]
```

## Stages

1. **Plan** — the `planner` agent (or the `plan-feature` skill) turns a request or a
   `PROMPT.md` phase into increments that each end in a green gate. No code is written
   in this stage.
2. **Implement** — the `implementer` agent carries out a bounded plan. When the change
   is protocol-heavy it delegates to `protocol-engineer`; when it is UI-heavy, to
   `workbench-engineer`. Each increment closes with the gates from the
   `verify-change` skill.
3. **Test** — the `test-engineer` agent adds or repairs coverage and proves the
   invariants with `tests/unit/test_layer_boundaries.py` and the integration suite.
4. **Review** — the `reviewer` agent audits against `AGENTS.md` and the
   `review-safety` skill. Findings cite file and rule; the verdict is approve, approve
   with nits, or request changes.
5. **Release** — the `release-engineer` agent runs the `release-check` skill, builds
   and smoke-tests bundles, and stops. The operator performs the tag/push/publish.

## Roles

| Agent | Kind | Tools | Purpose |
|---|---|---|---|
| `planner` | planning | read, search, todo, agent | Produce executable plans; never edits. |
| `implementer` | general build | read, edit, search, execute, todo | Execute a bounded plan with the smallest correct change. |
| `protocol-engineer` | specialist | read, edit, search, execute | asyncua behaviour, security, guarded operations. |
| `workbench-engineer` | specialist | read, edit, search, execute | Docks, editor grid, settings, palette, themes, async bridge. |
| `test-engineer` | quality | read, edit, search, execute | Unit/offscreen/integration/recording/boundary tests. |
| `reviewer` | audit | read, search, agent | Find invariant violations and test gaps; never edits. |
| `release-engineer` | release | read, search, execute | Gates, version, changelog, bundles; never publishes. |

## Skills

| Skill | Use when |
|---|---|
| `plan-feature` | Turning a request or phase into an executable plan. |
| `verify-change` | Proving a change with the right gate set before review. |
| `review-safety` | Auditing anything that touches writes, security, credentials, recording or device traffic. |
| `release-check` | Preparing a tagged release and stopping before publishing. |

## Scoped instructions

`.github/instructions/` attaches the right rules automatically by file pattern:

| File | Applies to |
|---|---|
| `pure-domain-persistence.instructions.md` | `models/`, `exporters/`, `recording/`, pure top-level modules |
| `protocol-guarded-safety.instructions.md` | `opcua/`, `session.py` |
| `workbench-ui-async.instructions.md` | `gui/` |
| `testing-ci.instructions.md` | `tests/`, `.github/workflows/`, `.github/actions/`, `scripts/` |

## Validation

After any change to a customization file, run:

```bash
python3 scripts/validate_customizations.py
```

It checks YAML frontmatter, that each skill `name` matches its folder, that agent tool
aliases are valid, that backticked path-like tokens exist or are allowlisted, that
commands use allowlisted prefixes, and that relative links resolve. Keep it at exit 0.
Fix the file rather than loosening the validator; a deliberate exception goes into
`scripts/customization_allowlist.json` with a reason.

## Rules for every stage

- Read `AGENTS.md` first; it is the source of truth for commands and invariants.
- The reference Explorer project is read-only; copy patterns, never import or edit it.
- No device traffic to real hardware, and no commit/tag/push/release, without explicit
  operator authorization in the conversation.
