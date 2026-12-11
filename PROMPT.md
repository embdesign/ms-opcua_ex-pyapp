## Plan: OPC UA Workbench greenfield desktop application

Create **OPC UA Workbench** in ms-opcua_exen-pyapp: a new Python/PySide6 application for Windows and Linux, with the existing Explorer’s workflow breadth, durable recording/offline analysis, and VS Code-like ergonomics.

The existing OPC UA Explorer will serve only as a behavioral and testing reference. Application, domain, and protocol code will be written anew using maintained libraries.

### Product decisions

- **Stack:** Python 3.11–3.13, PySide6, asyncua, cryptography, SQLite, uv, hatchling.
- **Platforms:** Windows 10/11 x64 and mainstream Linux x64.
- **Distribution:** native, unsigned PyInstaller archives initially.
- **Compatibility:** new versioned formats, with selective import of Explorer snapshots and sequence documents.
- **Credentials:** memory-only passwords and private-key passwords.
- **Agent workflow:** seven role-based agents and four reusable agent skills, avoiding deprecated prompt-file handoffs.

### Target workbench

- Activity bar for Sessions, Address space, Recordings, Sequences, Compare, and Settings.
- Central editor grid with horizontal/vertical splitting.
- Movable, tabified, floating, resizable, and hideable docks.
- Named machine-local layouts and **Reset layout**.
- Searchable command palette and configurable shortcuts.
- Light, dark, and system themes.
- Searchable Basic/Advanced settings editor.
- Workflow-local advanced controls that summarize hidden non-default values.
- Persistent layouts kept separate from portable project files.
- Hiding a panel never connects, disconnects, subscribes, or stops recording.

### Implementation phases

**Phase 0 — Agent workflow and product contract**

1. Replace the empty PROMPT.md with the agreed product brief and acceptance criteria.
2. Create a concise root agent guide covering commands, architecture, safety, testing, documentation, and authorization rules.
3. Add four scoped instruction files:
   - Pure Python domain and persistence
   - OPC UA protocol and guarded-operation safety
   - Workbench UI, docking, settings, and async behavior
   - Testing and CI
4. Add seven custom agents:
   - Planner
   - Implementer
   - Protocol Engineer
   - Workbench Engineer
   - Test Engineer
   - Reviewer
   - Release Engineer
5. Add four reusable skills:
   - `plan-feature`
   - `verify-change`
   - `review-safety`
   - `release-check`
6. Document the manual workflow: **Planner → Implementation/Specialist → Tests → Review → Release**.
7. Add validation for YAML, skill names, tool restrictions, links, and stale file/command references. Verify discovery in fresh Copilot-harness chats.

**Phase 1 — Bootstrap and vertical slice**

1. Create the project, lockfile, domain models, settings, trust store, project schemas, logging, and redaction.
2. Implement the asyncio/Qt bridge and per-session composition root.
3. Verify all used asyncua APIs against the installed version.
4. Deliver one complete vertical slice: **connect → browse → inspect → disconnect**.
5. Introduce the activity bar, editor area, inspector dock, log dock, and representative demo server immediately.

**Phase 2 — Read-only engineering workflows**

- Graph-aware browsing and node inspection.
- Bounded address-space downloads.
- JSON, CSV, and NodeSet2 export/import.
- Server diagnostics.
- Live monitoring, events, condition-state reads, and history.
- Trends, functional checks, reports, and snapshot comparison.
- Explicit warnings for partial, inaccessible, or differently scoped data.

**Phase 3 — Complete workbench ergonomics**

- Dock registry, editor-grid controller, and session-context mediator.
- Split editors and side-by-side sessions.
- Named layouts, reset, migration, and corrupt-state recovery.
- Settings registry, command palette, themes, and shortcut conflict reporting.
- Model/view-based high-volume trees, tables, and logs.
- Keyboard navigation, focus restoration, accessibility, and native multi-monitor checks.

**Phase 4 — Recording and offline analysis**

- SQLite WAL storage with one writer and transactional batches.
- Record live values, events, connection transitions, gaps, and operation audit outcomes.
- Preserve data before GUI truncation or event stringification.
- Bounded **drop-newest** backpressure with persisted gap evidence.
- Manual retention by default; optional explicitly enabled age/size limits.
- Offline query, trends, replay, pause/seek/speed, and streamed JSON/CSV export.
- Replay must never construct a client or contact a server.
- Initial target: **4 sessions, 200 streams, 100 values/s sustained**.
- No claim of lossless recording, power-loss durability, encryption at rest, or high-rate historian performance.

**Phase 5 — Guarded operations, sequences, and CLIs**

- Typed writes and method calls with preview, explicit authority, one send, and read-back evidence.
- Optional explicit restore, metadata writes, node management, and bounded FileType transfers.
- Device-neutral sequence editor/runner with dry-run, gate release in `finally`, and cancellation semantics.
- Qt-free headless adapters over the same services.
- Architecture tests preventing alternate write paths or default authorization.

**Phase 6 — Release hardening**

- Ruff, pure-module mypy, customization validation, and architecture tests.
- Python 3.11–3.13 unit matrix.
- Full Linux offscreen/demo integration suite.
- Windows unit and recording tests.
- Native Windows/Linux bundles and artifact smoke tests.
- Manual native docking, rendering, certificate, recording, and shutdown checks.
- No commit, tag, push, or release without explicit operator authorization.

### Verification highlights

1. Customization files are discoverable and roles respect their tool restrictions.
2. The vertical slice runs against the local demo server and shuts down cleanly.
3. Layouts survive a second-window round-trip and recover safely from invalid state.
4. Project loading and offline replay cause no device activity.
5. Process-kill tests prove committed recording batches recover without partial transactions.
6. Backpressure, disk-full, and shutdown failures produce explicit partial/gap states.
7. Secret sentinels do not appear in databases, WAL files, exports, or logs.
8. Native Windows and Linux checks supplement headless testing.

### Scope boundaries

Excluded from the first release: PubSub, GDS, reverse connect, NodeSet2 authoring, full alarm-transition tracking, OS keychain integration, encryption at rest, multi-process recording, scripting/plugins, installers, signing, auto-update, and macOS.

No changes will be made to the existing Explorer or DCP projects. No automated operations will target real lab or production equipment without explicit authorization.
