---
name: review-safety
description: "Audit a change or module in the OPC UA Workbench for safety-invariant violations. Use before merging anything that touches writes, security, credentials, recording honesty, device traffic or guarded operations. Walks the safety checklist and reports findings with file-level evidence."
---

# Review safety invariants

## Scope

Applies to `opcua/`, `writes/`, `sequences/`, `recording/`, `config.py`, `operator_text.py` and any
GUI surface that triggers device traffic.

## Checklist

1. **Security** — endpoint selected explicitly; no fallback to a weaker policy; approved DER bytes
   passed to `set_security`; a refusal is an error.
2. **Authority** — every sender takes a keyword-only authority object with no default; the GUI and
   CLIs pass it from a real dialog/flag; no session-wide "writes enabled" flag.
3. **Shape of a send** — one target, one send, no retry, no rollback, no batch, no broadcast.
4. **Evidence** — a read-back is reported as evidence, never as proof of persistence.
5. **Unknown outcomes** — timeout and cancellation are `outcome_unknown`, not "failed" or "absent".
6. **Credential hygiene** — memory-only, `repr=False`, never logged, absent from documents; redaction
   filter still eager.
7. **Recording honesty** (Phase 4) — gaps persisted, drop-newest bounded, no lossless claim, replay
   constructs no client.
8. **Operator text** — consequences stated once in `operator_text.py`; a dialog cannot understate
   what it does.
9. **Tests** — an integration test proves the refusal path and the success path; a boundary test
   prevents the alternate path from reappearing.

## Output

Findings ordered by severity with the exact file and the violated rule. If clean, say "no blocking
findings" and list what you could not evidence (e.g. Windows-only code paths).
