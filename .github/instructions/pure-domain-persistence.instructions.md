---
description: "Rules for the pure Python domain and persistence layers: models, config, defaults, project documents, layouts, logging and operator text. Use when writing or reviewing code that must stay free of asyncua and Qt, or when touching a versioned file format."
applyTo: "src/opcua_workbench/{models,config.py,defaults.py,project.py,layouts.py,errors.py,logging_setup.py,operator_text.py}"
---

# Pure domain and persistence

These modules must import neither `asyncua` nor Qt (`PySide6`). They are the only place where
persisted formats and numeric bounds are defined.

## Rules

- One definition per fact. Numeric bounds live in `defaults.py`; never repeat a literal in a model,
  a page or a project document. Domain state lives in `models/`, which re-exports every public name
  through `models/__init__.py`, so callers always use `from opcua_workbench.models import ...`.
- Every persisted document carries `format` and `version`. A loader refuses a newer version with a
  "written by a newer build" error and filters unknown keys instead of failing on them.
- Writes are atomic: serialise, write to a sibling temporary file, then replace. A corrupt file is
  reported and preserved (for layouts, renamed with a `.bak` suffix) and the caller falls back to
  defaults — never a silent reset.
- Secrets never enter a persisted document. `config.assert_no_secrets(payload)` runs before every
  write; `ConnectionSettings` keeps passwords in `field(repr=False)` so they cannot leak through
  logging.
- The trust store authorises connections from `entries` only. Anchors and CRLs are evidence, never
  an authorisation.
- Layout documents are machine-local (`layouts.py`, config directory) and are never merged into a
  project file. A project document holds portable intent only: endpoints, start nodes, page
  selection, never geometry and never secrets.
- Operator-facing safety text is written once in `operator_text.py` and consumed by the GUI and the
  CLIs. Widgets may format it but must not restate the consequences.
- Keep the modules typed: `uv run mypy` covers this list, so annotate public functions and
  dataclass fields.

## Verification

- `uv run pytest tests/unit -q` (round-trips, version refusal, secret refusal, corrupt-state
  recovery).
- `uv run mypy` and `uv run ruff check src tests scripts`.
- `tests/unit/test_layer_boundaries.py` proves the modules import neither asyncua nor Qt.
