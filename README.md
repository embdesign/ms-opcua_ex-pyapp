# OPC UA Workbench (`ms-opcua_exqn-pyapp`)

A greenfield desktop OPC UA engineering workbench for Windows and Linux: the workflow
breadth of the OPC UA Explorer, durable recording with offline analysis, and VS
Code-like workbench ergonomics (activity bar, dockable panels, split editors, command
palette, themes).

- Product contract and delivery phases: [`PROMPT.md`](PROMPT.md)
- Working rules for humans and agents: [`AGENTS.md`](AGENTS.md)
- Agent workflow (roles, skills, validation): [`docs/agent-workflow.md`](docs/agent-workflow.md)

The application is being built phase by phase per `PROMPT.md`.

Status: **Phase 1 in progress**. The connect → browse → inspect → disconnect
vertical slice works end to end (GUI pages, docks, themes, demo server):

```bash
uv sync
uv run opcua-workbench        # launch the GUI
uv run opcua-wb-demo-server   # a local demo server to connect to
uv run pytest                 # run the test suite
```

The remaining phases (export, monitoring, recording, guarded writes, headless
CLIs, packaging) are planned in `PROMPT.md` and marked as such in `AGENTS.md`.
