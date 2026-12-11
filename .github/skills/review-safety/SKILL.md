---
name: review-safety
description: "Audit a change or module in the OPC UA Workbench for safety-invariant violations. Use before merging anything that touches writes, security, credentials, recording honesty, device traffic, or guarded operations. Walks the safety checklist and reports findings with file-level evidence."
---

# Review safety

Audit against the safety invariants. Read [the safety checklist](./references/safety-checklist.md)
and work through every item; do not skip one because it "obviously" holds.

## When to use

- A change touches a guarded operation, security/identity, credentials, recording,
  device traffic, or the outcome vocabulary.
- Before a release, as part of the release checklist.

## Procedure

1. Read `AGENTS.md` and the protocol/UI/persistence instruction file for the changed
   paths.
2. Walk the safety checklist. For each item, find the code or test that satisfies it —
   cite file and location. An item with no evidence is a finding.
3. Confirm the one-owner boundaries still hold (only `session_setup.py` builds a
   client; only the owning modules send; every sender keeps a keyword-only
   `authorization` with no default).
4. Confirm honesty: a timeout is `outcome_unknown`, a read-back is evidence not proof,
   partial/dropped data is warned about, a collapsed options row names its hidden
   non-defaults.
5. Confirm credentials stay memory-only and the redaction filter is eager.

## Output

Findings with severity (blocker / should-fix / nit), file, violated rule, and suggested
fix, then an explicit verdict. Do not edit files.
