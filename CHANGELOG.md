# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); the version is read from
the installed distribution metadata (`pyproject.toml` is the only place to bump it).

## [0.1.0] - Phase 1 (in progress)

### Added
- Product contract (`PROMPT.md`), working rules (`AGENTS.md`) and the agent
  workflow (`.github/` customizations, `docs/agent-workflow.md`) with a
  self-checking validator (`scripts/validate_customizations.py`).
- Pure domain layer: `models/` package, `config.py` (settings + trust store),
  `defaults.py`, `project.py`, `errors.py`, `logging_setup.py` (secret redaction,
  `LogBus`), `formatting.py`.
- Protocol layer over `asyncua==2.1.0`: `opcua/session_setup.py` (the only client
  factory), `browse.py` (session-level browse with continuation points),
  `attributes.py`, `node_reader.py`, `node_ids.py`, `security.py` (endpoint
  selection without silent downgrade), `ua_names.py`, `serialize.py`,
  `value_read.py`, `engineering.py`, `path_support.py`, `certificate_chain.py`,
  and the `OpcUaService` façade.
- Composition root `session.py` (`build_service` / `open_session_context`).
- Demo server (`demo/demo_server.py`, `opcua-wb-demo-server`).
- GUI shell (`opcua-workbench`): activity bar, Connection and Address-space pages,
  Inspector and Log docks, light/dark/system themes persisted in settings,
  ordered shutdown.
- Verified asyncua API record: `docs/api-verification.md` (sections are added as
  the features that need them land).
