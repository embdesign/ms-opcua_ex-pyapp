---
description: "Rules for the pure Python domain and persistence layers: models package, config, defaults, project documents, exporters, recording storage core, compare, reporting, formatting, operator text. Use when writing or reviewing code that must stay free of asyncua and Qt, or when touching versioned file formats or SQLite storage."
applyTo: ["src/opcua_workbench/models/**", "src/opcua_workbench/exporters/**", "src/opcua_workbench/recording/**", "src/opcua_workbench/config.py", "src/opcua_workbench/defaults.py", "src/opcua_workbench/project.py", "src/opcua_workbench/formatting.py", "src/opcua_workbench/operator_text.py", "src/opcua_workbench/errors.py", "src/opcua_workbench/logging_setup.py", "src/opcua_workbench/compare.py", "src/opcua_workbench/reporting.py", "src/opcua_workbench/trend.py", "src/opcua_workbench/sequence_document.py"]
---

# Pure domain and persistence

These modules are the testable core. They run without a display, without a network and
without `asyncua` — the layer-boundary test imports each of them in a subprocess and
fails if `asyncua`, `PySide6`, `PySide2` or `shiboken6` ever appears in `sys.modules`.

## Hard rules

- Never import `asyncua`, `PySide6`/`PyQt`, `asyncio`-driven GUI code or anything that
  opens a socket or a device. Pure functions and dataclasses over plain data only.
- Public shapes are `@dataclass` (with `slots=True` where practical) and `StrEnum`/`Enum`.
  Return dataclasses or strings from new helpers so tests need no Qt and no server.
- Numeric bounds live once in `defaults.py`; models and tabs consume the constants —
  never re-introduce a literal bound in a caller.
- Outcome vocabulary is a single enum family in the models package. A timeout is
  `outcome_unknown`, never "failed" and never "absent". Never assign a result-state
  string literal outside the enum module.
- Safety-relevant operator text (equipment warnings, guarded-operation confirmations,
  connection diagnostics) lives in `operator_text.py` only. Widgets format, never word.

## Versioned documents

- Every persisted document carries `format` and `version` keys. Refuse a newer version
  with an explicit "written by a newer build" error; keep older versions loadable.
- Loaders filter unknown keys (`_known()` pattern) so a newer build cannot inject fields,
  and coercion helpers fall back to defaults instead of raising on bad scalars.
- Writers are atomic: write a temp file in the target directory, then `Path.replace()`.
- Project files and sequence documents pass `assert_no_secrets()` before parsing and
  before writing. Passwords, key passwords, tokens and certificate bytes are refused by
  structure (no such field) **and** by the structural check.

## SQLite recording storage (`recording/`)

- WAL mode, one writer thread, transactional batches. Readers never block the writer.
- Backpressure is bounded **drop-newest** and every drop is persisted as gap evidence.
  Never claim lossless recording, power-loss durability or encryption at rest.
- Retention is manual by default; age/size pruning exists only behind an explicit
  opt-in setting.
- The storage core never constructs an OPC UA client and never contacts a server.
  Replay and offline analysis read committed rows only.

## Testing expectations

- New pure behaviour gets a unit test in `tests/unit/` (network-free, Qt-free, fast).
- Exported documents are round-tripped in tests: write, re-read, compare field by field.
- Secret-sentinel tests: register a sentinel password, exercise the feature, assert the
  sentinel is absent from databases, WAL files, exports and log output.
