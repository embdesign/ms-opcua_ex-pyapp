---
description: "Rules for the OPC UA protocol layer and guarded-operation safety: session setup, browse, attributes, subscriptions, history, events, condition state, write service, node management, file transfer, security and certificates. Use when writing or reviewing any asyncua call, security/identity handling, or an operation that can change a server."
applyTo: ["src/opcua_workbench/opcua/**", "src/opcua_workbench/session.py"]
---

# OPC UA protocol and guarded-operation safety

This layer is the only code allowed to talk to a device. Safety invariants here are
product requirements, not style preferences.

## One owner per capability

- `opcua/session_setup.py` is the **only** module that constructs an `asyncua.Client`
  (and the only one that opens a temporary channel for GetEndpoints / FindServers).
  Everything else receives a client or a session.
- `opcua/write_service.py` is the **only** module that parses and sends a Value, a
  metadata attribute or a method call. `opcua/node_management.py` is the only AddNodes /
  DeleteNodes path. `opcua/file_transfer.py` is the only FileType path.
  `opcua/history_service.py` is the only HistoryRead **and** HistoryUpdate path.
  `opcua/condition_state.py` is read-only and must call no mutating method.
- Every sending function takes a keyword-only `authorization` with **no default**, so a
  write cannot be sent without naming the operator dialog or sequence document that
  asked for it. Architecture tests enforce both facts.

## Verified APIs only

- Never invent an asyncua API, attribute id or behaviour. Verify it against the
  installed package and record the fact in `docs/api-verification.md` before using it.
- Known traps (verify still true for the installed version, then rely on them):
  `client.session` does not exist — use `client.uaclient.session`;
  `Node.get_children_descriptions()` never releases continuation points, so browsing is
  implemented by hand with Browse/BrowseNext and explicit release;
  `session.read()` does not raise on bad StatusCodes — check `DataValue.StatusCode`;
  `ua.StatusCode` needs `.value`, not `int()`; `ua.ExtensionObject` is frozen and keeps
  `Encoding == 0`; `ua.LocalizedText` takes Text before Locale; `AccessLevel` and
  `EventNotifier` are bit **positions**, `AttributeWriteMask` and `AccessRestrictions`
  are bit **masks** — never share a decoder between them.

## Safety invariants — do not weaken

- No silent security downgrade. Endpoint selection raises when the requested
  policy/mode pair is not advertised; it never falls back to a weaker one.
- `set_security()` always receives **approved** server-certificate DER bytes. Never pass
  `None` (that would install whatever the discovery channel returned).
- No credentials in profiles, projects or logs. Passwords arrive from memory or a prompt,
  are registered with the redactor, and never appear in argv.
- Read-only by default. A guarded operation runs only for an explicitly configured,
  explicitly confirmed **single** target. One send, no automatic retry, no batch, no
  rollback. A cancelled in-flight write is `outcome_unknown`.
- A read-back is **evidence**, never proof of persistence. A condition state the server
  does not expose is reported as *not exposed*, never as `False`.
- Subscriptions: a newly created monitored item reports its current value immediately, so
  "no value change" is not a failure. Creation and notification are separate facts.

## Error handling

- Wrap transport failures in the domain error hierarchy (`errors.py`) with operator-facing
  text; never leak a raw `ServiceFault` string into a status bar.
- Release continuation points, subscriptions and sessions in `finally`. A best-effort
  disconnect swallows everything except `asyncio.CancelledError`, which it re-raises.
