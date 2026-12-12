# OPC UA Workbench

A desktop OPC UA client for engineering work, built with Python, PySide6 and `asyncua`.
It opens a dockable workbench, browses an address space lazily, and shows every attribute with its
own status instead of pretending an unreadable fact is empty.

**Status: Phase 1** — the vertical slice (connect → browse → inspect → disconnect) works against the
bundled demo server. Nothing in this build writes to a device; the activity bar already carries the
later activities, and each one says exactly what is not built yet.

## Requirements

- Python 3.11–3.13
- Linux x64 or Windows 10/11 x64
- A reachable OPC UA server (the demo server below needs nothing)

## Install and run

```bash
uv sync
uv run opcua-workbench
```

Machine checks:

```bash
uv run opcua-workbench --version                                  # prints the version, no window
QT_QPA_PLATFORM=offscreen uv run opcua-workbench --self-check     # starts and exits through shutdown
```

## Five-minute walkthrough

1. Start the demo server in a terminal:

   ```bash
   uv run opcua-wb-demo-server --port 4840
   ```

   It prints `Demo server listening on opc.tcp://127.0.0.1:4840`.

2. Start `uv run opcua-workbench`.
3. In **Sessions**, press **Discover endpoints**, then **Connect**. The status line names the server,
   the endpoint and the identity actually used (`None/None`, anonymous).
4. The **Address space** page opens and browses `i=85`. Expand `Line1` and select `Temperature`.
5. The **Inspector** dock shows the attributes, the value (`21.5`), the timestamps and the ValueRank
   (`-1 (scalar)`). Selecting `Samples` shows `0 (one or more dimensions)` — OPC UA ValueRank 0 is
   not a scalar.
6. Press **Disconnect**. The tree is cleared; nothing is sent afterwards.

## What this build deliberately does not do

- No write, method call, node management or file transfer. There is no write path in the code.
- No secure connection yet: endpoint discovery and selection exist and a secure request is refused
  rather than downgraded, but the certificate-approval dialog arrives with the security work.
- No recording, sequences or comparison — their activities say so in the window.

## Layout and settings

Settings and named layouts are machine-local, in the per-user configuration directory
(`~/.config/opcua-workbench` on Linux, `%APPDATA%\opcua-workbench` on Windows). A layout records
dock geometry only. Project documents (Phase 2) record endpoints and start nodes, never credentials
and never geometry. **Hiding a panel or loading a layout never connects, disconnects or subscribes.**

## Architecture

| Layer | Modules | Rule |
|---|---|---|
| Domain | `models/`, `config.py`, `defaults.py`, `project.py`, `layouts.py`, `errors.py`, `logging_setup.py`, `operator_text.py` | no `asyncua`, no Qt |
| Protocol | `opcua/client_factory.py`, `node_reader.py`, `security.py`, `service.py` | one client construction site; one composition root |
| GUI | `gui/async_runner.py`, `shell.py`, `editor_grid.py`, `browser_model.py`, `pages/` | one asyncio bridge; widgets never await |

`tests/unit/test_layer_boundaries.py` enforces the rules in subprocesses.

## Tests

```bash
uv run pytest tests/unit -q      # fast, network- and Qt-free
uv run pytest -q                 # full suite, offscreen Qt and demo servers
uv run ruff check src tests scripts
uv run mypy
python3 scripts/validate_customizations.py
```

## License

MIT.
