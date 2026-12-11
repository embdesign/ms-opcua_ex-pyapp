# Safety checklist

Every item needs code or test evidence (file + location). No evidence = finding.

## Device traffic

- [ ] Only `opcua/session_setup.py` constructs an `asyncua.Client` (AST test).
- [ ] Every send path is the owning module: `write_service.py`, `node_management.py`,
      `history_service.py`, `file_transfer.py` (AST tests).
- [ ] Every sender takes keyword-only `authorization` with **no default**
      (signature test).
- [ ] One send per operation: no automatic retry, no batch, no rollback path.
- [ ] A cancelled in-flight write/call is reported `outcome_unknown`, not failed.
- [ ] Read-backs are labelled evidence, never proof of persistence.

## Security and identity

- [ ] `set_security()` always receives approved DER bytes; never `None`.
- [ ] Endpoint selection raises on a missing policy/mode pair; no downgrade.
- [ ] Trust-store entries alone authorize a connection; anchors and CRLs never do.
- [ ] No OCSP/network call inside certificate chain inspection.

## Credentials and data

- [ ] Passwords/key passwords exist only in memory; never in argv, profiles, projects
      or logs.
- [ ] The redaction filter formats eagerly (args and tracebacks cannot leak lazily).
- [ ] `assert_no_secrets()` runs before parsing and before writing a document.
- [ ] Secret-sentinel test covers databases, WAL files, exports and log output.

## Honesty

- [ ] Timeout = `outcome_unknown`; never "failed", never "absent".
- [ ] A condition state the server does not expose is *not exposed*, never `False`.
- [ ] Partial downloads, dropped rows (drop-newest gaps), missing refresh events and
      scope mismatches are warned about explicitly.
- [ ] A collapsed options row names every hidden non-default value.
- [ ] Hiding a panel provably causes no connect/disconnect/subscribe/stop-recording.

## Recording

- [ ] One writer thread, WAL, transactional batches; process-kill recovers committed
      batches with no partial transactions.
- [ ] Retention is manual by default; pruning is opt-in.
- [ ] Replay/offline analysis construct no client and open no socket (asserted).
- [ ] No claim of lossless recording, power-loss durability or encryption at rest.

## Process

- [ ] The GUI shutdown order is intact (widgets destroyed before finalization).
- [ ] No commit, tag, push or live-hardware operation happened without operator
      authorization in the conversation.
