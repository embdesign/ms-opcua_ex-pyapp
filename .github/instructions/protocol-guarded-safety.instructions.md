---
description: "Rules for the OPC UA protocol layer and guarded-operation safety: session setup, browse, attributes, security, certificates, subscriptions, history, events, writes and file transfer. Use when writing or reviewing any asyncua call, identity/security handling, or an operation that can change a server."
applyTo: "src/opcua_workbench/opcua/**,src/opcua_workbench/writes/**,src/opcua_workbench/sequences/**,src/opcua_workbench/cli*.py"
---

# Protocol layer and guarded operations

## Verified-API rule

Never invent an asyncua API, an attribute, a StatusCode or a wire constant. Verify it against the
installed `asyncua==2.1.0` and record the result in `docs/api-verification.md` in the same change.
A fact that is not recorded there is not a fact this project may rely on.

## Single paths

- `opcua/client_factory.py` is the only module that constructs an `asyncua.Client`. A session-less
  lookup uses a short-lived client inside it and closes it in `finally`.
- `opcua/service.py` is the composition root: pages and CLIs call it, never the client.
- `opcua/node_reader.py` owns browse and read. Browse uses explicit `Browse`/`BrowseNext` and
  releases continuation points in `finally`; a released call must not leak a continuation point.
- Writes and method calls (Phase 5) exist only in `writes/`, are prepared before they are sent,
  need a keyword-only authority object, are sent once, and report the read-back as evidence.

## Safety rules

- No silent security downgrade: `select_endpoint` raises instead of choosing a weaker policy, and
  `set_security` always receives explicitly approved DER bytes.
- One target, one send. No automatic retry, no rollback, no batch or broadcast path.
- A cancelled in-flight operation is `outcome_unknown`; a timeout is `outcome_unknown`; an
  acknowledgement is never proof of persistence.
- Read-only checks stay read-only. A refresh or query that stores nothing needs no dialog; anything
  that changes the server needs one, with text from `operator_text.py`.
- Memory-only credentials: never put a password in a log record, an exception message or a
  document.

## Errors

Distinguish "the server said no" (StatusCode) from "we do not know" (timeout/cancel) and from "our
request was wrong" (validation). Map asyncua exceptions to the project's error hierarchy in the
service layer, not in widgets.
