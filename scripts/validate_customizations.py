#!/usr/bin/env python3
"""Validate the agent customization files in this repository.

Checks, for every file under ``.github/agents``, ``.github/instructions`` and
``.github/skills`` plus the root ``AGENTS.md`` and ``README.md``:

* the YAML frontmatter parses with the deliberately simple parser below
  (flat ``key: value`` pairs only — no nested maps, no tabs);
* required keys are present (``description`` everywhere, ``name`` for skills);
* a skill's ``name`` equals its folder name and is lowercase ``[a-z0-9-]``;
* an agent's ``tools`` entries are known aliases;
* every relative link in a body resolves to an existing file;
* every backticked token that looks like a repo path exists, or matches a glob in
  ``scripts/customization_allowlist.json`` (for planned Phase 1+ files);
* every fenced ``bash`` line starts with an allowlisted command prefix.

Fenced code blocks are skipped for the token checks. Exit code 0 means clean, 1
means findings were printed. Standard library only; run with::

    python3 scripts/validate_customizations.py
"""

from __future__ import annotations

import fnmatch
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ALLOWLIST_PATH = REPO / "scripts" / "customization_allowlist.json"

KNOWN_TOOLS = {
    "read",
    "edit",
    "search",
    "execute",
    "web",
    "agent",
    "todo",
}

# A backticked token is treated as a repo path when it contains a slash and starts
# with one of these top-level directories. Anything else with a slash (a URL, a
# glob, a module path like ``a.b.c``) is not checked for existence.
PATH_ROOTS = (
    "src/",
    "tests/",
    "docs/",
    "scripts/",
    "packaging/",
    "examples/",
    ".github/",
)

BACKTICK = re.compile(r"`([^`\n]+)`")
LINK = re.compile(r"\[([^\]]+)\]\((\./[^)\s]+)\)")
FENCE = re.compile(r"^\s*(```|~~~)")


class Finding:
    def __init__(self, path: Path, message: str) -> None:
        self.path = path.relative_to(REPO)
        self.message = message

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


def parse_frontmatter(text: str, findings: list[Finding], path: Path) -> dict[str, str] | None:
    """Parse flat ``key: value`` frontmatter. Returns None when absent/invalid."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        findings.append(Finding(path, "missing YAML frontmatter (file must start with ---)"))
        return None
    body: list[str] = []
    closed = False
    for line in lines[1:]:
        if line.strip() == "---":
            closed = True
            break
        body.append(line)
    if not closed:
        findings.append(Finding(path, "frontmatter is not closed with ---"))
        return None
    data: dict[str, str] = {}
    for raw in body:
        if not raw.strip():
            continue
        if raw[0] in " \t":
            findings.append(Finding(path, f"frontmatter value must be flat, not indented: {raw.strip()!r}"))
            continue
        if "\t" in raw:
            findings.append(Finding(path, f"frontmatter must not contain tabs: {raw.strip()!r}"))
            continue
        if ":" not in raw:
            findings.append(Finding(path, f"frontmatter line is not key: value: {raw!r}"))
            continue
        key, _, value = raw.partition(":")
        data[key.strip()] = value.strip()
    return data


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def strip_fences(lines: list[str]) -> list[str]:
    """Return the body lines that are outside fenced code blocks."""
    out: list[str] = []
    in_fence = False
    for line in lines:
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append(line)
    return out


def strip_fences_with_flag(lines: list[str]) -> list[tuple[str, bool]]:
    """Return ``(line, in_fence)`` for every original line."""
    out: list[tuple[str, bool]] = []
    in_fence = False
    for line in lines:
        if FENCE.match(line):
            out.append((line, True))
            in_fence = not in_fence
            continue
        out.append((line, in_fence))
    return out


def load_allowlist(findings: list[Finding]) -> tuple[set[str], list[str]]:
    if not ALLOWLIST_PATH.exists():
        findings.append(Finding(ALLOWLIST_PATH, "allowlist file is missing"))
        return set(), []
    try:
        data = json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # pragma: no cover - defensive
        findings.append(Finding(ALLOWLIST_PATH, f"allowlist is not valid JSON: {exc}"))
        return set(), []
    prefixes = {str(p) for p in data.get("command_prefixes", [])}
    globs = [str(g) for g in data.get("path_globs", [])]
    return prefixes, globs


def path_exists_or_allowlisted(token: str, globs: list[str]) -> bool:
    token = token.rstrip("/")
    if (REPO / token).exists():
        return True
    if any(fnmatch.fnmatch(token, glob) for glob in globs):
        return True
    return any(fnmatch.fnmatch(f"{token}/**", glob) for glob in globs)


def should_check_path(token: str) -> bool:
    """Only verify a path whose top-level directory already exists.

    A token under a not-yet-created tree (``src/``, ``tests/``, ``packaging/``) is
    entirely planned and is skipped; a token under an existing tree (``docs/``,
    ``scripts/``, ``.github/``) is checked for real, with the allowlist exempting
    specific planned files such as ``docs/api-verification.md``.
    """
    top = token.rstrip("/").split("/", 1)[0]
    return (REPO / top).is_dir()


def check_tokens(text: str, path: Path, findings: list[Finding], globs: list[str]) -> None:
    for line in strip_fences(text.splitlines()):
        for token in BACKTICK.findall(line):
            token = token.strip()
            if not token or " " in token:
                continue
            if "/" not in token:
                continue
            if any(ch in token for ch in "*?[]"):
                continue  # a glob pattern, not a literal path
            if (
                token.startswith(PATH_ROOTS)
                and should_check_path(token)
                and not path_exists_or_allowlisted(token.rstrip("/"), globs)
            ):
                findings.append(
                    Finding(path, f"backticked path does not exist or is not allowlisted: {token}")
                )


def check_links(text: str, path: Path, findings: list[Finding]) -> None:
    for line in strip_fences(text.splitlines()):
        for _label, target in LINK.findall(line):
            resolved = (path.parent / target).resolve()
            if not resolved.exists():
                findings.append(Finding(path, f"relative link does not resolve: {target}"))


def check_commands(text: str, path: Path, findings: list[Finding], prefixes: set[str]) -> None:
    for line, in_fence in strip_fences_with_flag(text.splitlines()):
        if not in_fence or FENCE.match(line):
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        first = stripped.split()[0]
        first = first.lstrip("$ ")
        if first and first not in prefixes:
            findings.append(Finding(path, f"fenced command starts with a non-allowlisted prefix: {first!r}"))


def check_agent(path: Path, data: dict[str, str], findings: list[Finding]) -> None:
    if "description" not in data or not unquote(data["description"]):
        findings.append(Finding(path, "agent frontmatter needs a non-empty description"))
    tools = data.get("tools")
    if tools is not None:
        value = unquote(tools).strip()
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1]
            entries = [e.strip().strip("'\"") for e in inner.split(",")] if inner.strip() else []
            for entry in entries:
                if entry and entry not in KNOWN_TOOLS:
                    findings.append(Finding(path, f"unknown tool alias in tools: {entry!r}"))
        elif value not in {"", "[]"}:
            findings.append(Finding(path, "tools must be a bracketed list, e.g. [read, search]"))
    for forbidden in ("model", "hooks", "handoffs"):
        if forbidden in data:
            findings.append(
                Finding(path, f"frontmatter key {forbidden!r} is not allowed (keep frontmatter flat and simple)")
            )


def check_instruction(path: Path, data: dict[str, str], findings: list[Finding]) -> None:
    if "description" not in data or not unquote(data["description"]):
        findings.append(Finding(path, "instruction frontmatter needs a non-empty description"))


def check_skill(dir_path: Path, path: Path, data: dict[str, str], findings: list[Finding]) -> None:
    name = unquote(data.get("name", ""))
    if not name:
        findings.append(Finding(path, "skill frontmatter needs a name"))
        return
    if name != dir_path.name:
        findings.append(Finding(path, f"skill name {name!r} does not match folder {dir_path.name!r}"))
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
        findings.append(Finding(path, f"skill name {name!r} is not lowercase alphanumeric with hyphens"))
    if "description" not in data or not unquote(data["description"]):
        findings.append(Finding(path, "skill frontmatter needs a non-empty description"))
    if len(unquote(data.get("description", ""))) > 1024:
        findings.append(Finding(path, "skill description exceeds 1024 characters"))


def validate_file(path: Path, findings: list[Finding], prefixes: set[str], globs: list[str]) -> None:
    text = path.read_text(encoding="utf-8")
    parts = path.relative_to(REPO).parts
    kind = None
    if ".github" in parts and "agents" in parts:
        kind = "agent"
    elif ".github" in parts and "instructions" in parts:
        kind = "instruction"
    elif ".github" in parts and "skills" in parts and path.name == "SKILL.md":
        kind = "skill"

    data = None
    if kind is not None:
        data = parse_frontmatter(text, findings, path)
        if data is None:
            return
    if kind == "agent":
        check_agent(path, data, findings)
    elif kind == "instruction":
        check_instruction(path, data, findings)
    elif kind == "skill":
        check_skill(path.parent, path, data, findings)

    check_links(text, path, findings)
    check_tokens(text, path, findings, globs)
    check_commands(text, path, findings, prefixes)


def iter_customization_files() -> list[Path]:
    files: list[Path] = []
    for folder in (".github/agents", ".github/instructions", ".github/skills"):
        base = REPO / folder
        if base.exists():
            files.extend(sorted(p for p in base.rglob("*.md") if p.is_file()))
    for root_doc in ("AGENTS.md", "README.md"):
        doc = REPO / root_doc
        if doc.exists():
            files.append(doc)
    return files


def main() -> int:
    findings: list[Finding] = []
    prefixes, globs = load_allowlist(findings)

    files = iter_customization_files()
    if not files:
        print("no customization files found", file=sys.stderr)
        return 1

    for path in files:
        validate_file(path, findings, prefixes, globs)

    if findings:
        for finding in findings:
            print(f"FINDING: {finding}")
        print(f"\n{len(findings)} finding(s) across {len(files)} file(s).")
        return 1
    print(f"OK: {len(files)} customization file(s) validated, no findings.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
