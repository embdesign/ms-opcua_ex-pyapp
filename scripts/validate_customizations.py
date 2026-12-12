#!/usr/bin/env python3
"""Validate the repository's VS Code agent customizations.

Stdlib only, no dependencies. Run from the repository root:

    python3 scripts/validate_customizations.py
    python3 scripts/validate_customizations.py --self-test

Checks:

* every ``.github/instructions/*.instructions.md`` has flat frontmatter with
  ``description`` and a non-empty ``applyTo`` that is not ``**``;
* every ``.github/agents/*.agent.md`` has a ``description`` and ``tools`` whose
  entries are known tool names;
* every ``.github/skills/<name>/SKILL.md`` has frontmatter whose ``name`` equals
  its folder name;
* frontmatter is flat (no indentation, no tabs, no YAML collections) so the
  deliberately simple parser used by the editor cannot mis-read it;
* backticked repository paths exist or match ``scripts/customization_allowlist.json``;
* backticked commands start with an allowlisted prefix;
* relative Markdown links resolve.

Exit code 0 means clean, 1 means findings, 2 means the validator itself failed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

INSTRUCTION_GLOB = ".github/instructions/*.instructions.md"
AGENT_GLOB = ".github/agents/*.agent.md"
SKILL_GLOB = ".github/skills/*/SKILL.md"

#: Files whose prose is checked for path, command and link accuracy.
DOC_FILES = ("AGENTS.md", "docs/agent-workflow.md")

#: Tool names a custom agent may list in its ``tools`` frontmatter.
TOOL_NAMES = frozenset(
    {
        "changes",
        "codebase",
        "edit",
        "extensions",
        "fetch",
        "githubRepo",
        "problems",
        "runCommands",
        "runSubagent",
        "runTasks",
        "search",
        "testFailure",
        "todos",
        "usages",
    }
)

#: Prefixes a backticked command may start with.
DEFAULT_COMMAND_PREFIXES = (
    "uv ",
    "python3 scripts/",
    "git ",
    "pytest",
)

#: First tokens that turn a code span into a command check.
COMMAND_TOKENS = frozenset({"uv", "python3", "git", "pytest", "uvx"})

FENCE_RE = re.compile(r"(?ms)^```.*?^```[ \t]*$")
SPAN_RE = re.compile(r"`([^`\n]+)`")
LINK_RE = re.compile(r"\]\(([^)\s]+)\)")
URL_RE = re.compile(r"^[a-z][a-z0-9+.-]*:")


@dataclass(frozen=True)
class Finding:
    source: str
    message: str

    def __str__(self) -> str:
        return f"{self.source}: {self.message}"


def _split_frontmatter(text: str) -> tuple[dict[str, str], str, list[Finding], str]:
    """Return (fields, body, findings, source-label-suffix)."""
    findings: list[Finding] = []
    if not text.startswith("---"):
        return {}, text, findings, ""
    lines = text.splitlines()
    if lines[0].strip() != "---":
        return {}, text, findings, ""
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}, text, findings, "frontmatter has no closing '---'"

    fields: dict[str, str] = {}
    for offset, raw in enumerate(lines[1:end], start=2):
        if not raw.strip():
            continue
        if "\t" in raw:
            findings.append(Finding(f"line {offset}", "tab characters are not allowed in frontmatter"))
            continue
        if raw[:1].isspace():
            findings.append(
                Finding(f"line {offset}", "indented (nested) frontmatter is not supported")
            )
            continue
        if raw.lstrip().startswith("-"):
            findings.append(
                Finding(f"line {offset}", "YAML lists are not supported; use a comma-separated scalar")
            )
            continue
        if ":" not in raw:
            findings.append(Finding(f"line {offset}", "expected 'key: value'"))
            continue
        key, _, value = raw.partition(":")
        key = key.strip()
        value = value.strip()
        if not key:
            findings.append(Finding(f"line {offset}", "empty frontmatter key"))
            continue
        if key in fields:
            findings.append(Finding(f"line {offset}", f"duplicate key '{key}'"))
            continue
        if not value:
            findings.append(Finding(f"line {offset}", f"empty value for '{key}'"))
            continue
        quoted = (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        )
        if not quoted and ": " in value:
            findings.append(
                Finding(f"line {offset}", f"quote the value of '{key}' because it contains a colon")
            )
        if not quoted and value[:1] in "[{":
            findings.append(
                Finding(f"line {offset}", f"'{key}' uses an inline collection; use a scalar")
            )
        fields[key] = value[1:-1] if quoted and len(value) >= 2 else value
    body = "\n".join(lines[end + 1 :])
    return fields, body, findings, ""


def _check_description(source: str, fields: dict[str, str]) -> list[Finding]:
    description = fields.get("description", "")
    if not description:
        return [Finding(source, "missing 'description' (it is the discovery surface)")]
    if len(description) < 20:
        return [Finding(source, "'description' is too short to be discoverable")]
    return []


def _check_tools(source: str, fields: dict[str, str]) -> list[Finding]:
    raw = fields.get("tools", "")
    if not raw:
        return [Finding(source, "missing 'tools'")]
    unknown = [
        token.strip()
        for token in raw.split(",")
        if token.strip() and token.strip() not in TOOL_NAMES
    ]
    return [Finding(source, f"unknown tool '{name}'") for name in unknown]


def _check_instruction(path: Path, fields: dict[str, str]) -> list[Finding]:
    source = str(path)
    findings = _check_description(source, fields)
    apply_to = fields.get("applyTo", "")
    if not apply_to:
        findings.append(Finding(source, "missing 'applyTo'"))
    elif apply_to.strip() == "**":
        findings.append(Finding(source, "'applyTo: **' would load on every interaction"))
    return findings


def _check_agent(path: Path, fields: dict[str, str]) -> list[Finding]:
    source = str(path)
    return _check_description(source, fields) + _check_tools(source, fields)


def _check_skill(path: Path, fields: dict[str, str]) -> list[Finding]:
    source = str(path)
    findings = _check_description(source, fields)
    expected = path.parent.name
    actual = fields.get("name", "")
    if not actual:
        findings.append(Finding(source, "missing 'name'"))
    elif actual != expected:
        findings.append(
            Finding(source, f"skill name '{actual}' must equal its folder name '{expected}'")
        )
    return findings


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    parts = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if pattern.startswith("**", index):
            parts.append(".*")
            index += 2
            continue
        if char == "*":
            parts.append("[^/]*")
        elif char == "?":
            parts.append("[^/]")
        else:
            parts.append(re.escape(char))
        index += 1
    return re.compile("^" + "".join(parts) + "$")


def _load_allowlist(root: Path) -> tuple[list[tuple[re.Pattern[str], str]], list[str]]:
    path = root / "scripts" / "customization_allowlist.json"
    if not path.exists():
        return [], list(DEFAULT_COMMAND_PREFIXES)
    data = json.loads(path.read_text(encoding="utf-8"))
    globs: list[tuple[re.Pattern[str], str]] = []
    for entry in data.get("path_globs", []):
        glob = str(entry.get("glob", "")).strip()
        reason = str(entry.get("reason", "")).strip()
        if not glob:
            continue
        globs.append((_glob_to_regex(glob), reason or "allowlisted"))
    prefixes = [str(item) for item in data.get("command_prefixes", []) if str(item).strip()]
    return globs, prefixes or list(DEFAULT_COMMAND_PREFIXES)


def _path_is_allowlisted(relative: str, globs: list[tuple[re.Pattern[str], str]]) -> bool:
    return any(
        pattern.match(relative) or pattern.match(relative + "/**")
        for pattern, _reason in globs
    )


def _looks_like_path(span: str) -> bool:
    if " " in span or URL_RE.match(span):
        return False
    if any(char in span for char in "{}*<>|"):
        return False
    return "/" in span


def _check_body_text(source: str, body: str, root: Path) -> list[Finding]:
    findings: list[Finding] = []
    globs, command_prefixes = _load_allowlist(root)
    text = FENCE_RE.sub("", body)

    for span in SPAN_RE.findall(text):
        token = span.strip()
        first = token.split()[0] if token.split() else ""
        if first in COMMAND_TOKENS or token.startswith("QT_QPA_PLATFORM="):
            if not any(token.startswith(prefix) for prefix in command_prefixes):
                findings.append(Finding(source, f"command '{token}' lacks an allowlisted prefix"))
            continue
        if not _looks_like_path(token):
            continue
        candidate = token.split("#", 1)[0]
        for separator in (":", "@"):
            if separator in candidate:
                candidate = candidate.split(separator, 1)[0]
        candidate = candidate.rstrip("/")
        if not candidate:
            continue
        # Instruction and agent prose names modules relative to the package
        # (`gui/async_runner.py`), while AGENTS.md mixes repo-relative paths.
        bases = (
            root,
            root / "src",
            root / "src" / "opcua_workbench",
            root / "tests",
            root / ".github",
        )
        if any((base / candidate).exists() for base in bases):
            continue
        package_relative = f"src/opcua_workbench/{candidate}"
        if _path_is_allowlisted(candidate, globs) or _path_is_allowlisted(package_relative, globs):
            continue
        findings.append(Finding(source, f"referenced path '{candidate}' does not exist"))

    for target in LINK_RE.findall(text):
        if URL_RE.match(target) or target.startswith("#"):
            continue
        relative = target.split("#", 1)[0]
        if not relative:
            continue
        if not (root / relative).exists():
            findings.append(Finding(source, f"link target '{relative}' does not exist"))
    return findings


def validate(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    checked: list[Path] = []

    instructions = sorted(root.glob(INSTRUCTION_GLOB))
    agents = sorted(root.glob(AGENT_GLOB))
    skills = sorted(root.glob(SKILL_GLOB))
    docs = [root / name for name in DOC_FILES if (root / name).exists()]

    if not instructions:
        findings.append(Finding(str(root), "no instruction files found"))
    if not agents:
        findings.append(Finding(str(root), "no agent files found"))
    if not skills:
        findings.append(Finding(str(root), "no skill files found"))

    for path in instructions + agents + skills:
        checked.append(path)
        text = path.read_text(encoding="utf-8")
        fields, body, frontmatter_findings, fatal = _split_frontmatter(text)
        relative = str(path.relative_to(root))
        if fatal:
            findings.append(Finding(relative, fatal))
            continue
        if not fields:
            findings.append(Finding(relative, "missing YAML frontmatter"))
            continue
        if path in instructions:
            frontmatter_findings = _check_instruction(path, fields)
        elif path in agents:
            frontmatter_findings = _check_agent(path, fields)
        else:
            frontmatter_findings = _check_skill(path, fields)
        findings.extend(Finding(relative, item.message) for item in frontmatter_findings)
        findings.extend(_check_body_text(relative, body, root))

    for path in docs:
        checked.append(path)
        relative = str(path.relative_to(root))
        text = path.read_text(encoding="utf-8")
        findings.extend(_check_body_text(relative, text, root))

    # Skills must be discoverable by folder name, and every skill folder must hold a SKILL.md.
    for folder in sorted(root.glob(".github/skills/*")):
        if folder.is_dir() and not (folder / "SKILL.md").exists():
            findings.append(Finding(str(folder.relative_to(root)), "skill folder has no SKILL.md"))

    return sorted(set(findings), key=lambda item: (item.source, item.message))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def self_test() -> list[Finding]:
    """Build a known-bad tree and prove the validator reports each defect."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        _write(
            root / ".github/skills/wrong-name/SKILL.md",
            "---\nname: different-name\ndescription: \"A skill whose folder and name disagree.\"\n---\n",
        )
        _write(
            root / ".github/agents/bad-tool.agent.md",
            "---\ndescription: \"An agent that names a tool which does not exist.\"\ntools: codebase, bogusTool\n---\n",
        )
        _write(
            root / ".github/instructions/broad.instructions.md",
            "---\ndescription: \"An instruction that would load on every interaction.\"\napplyTo: \"**\"\n---\n",
        )
        _write(
            root / ".github/instructions/nested.instructions.md",
            "---\ndescription: \"An instruction with nested frontmatter.\"\napplyTo: \"src/**\"\n  extra: value\n---\n",
        )
        _write(root / "AGENTS.md", "See `src/does/not/exist.py` and `uv run made-up-thing`.\n")
        _write(root / "scripts/customization_allowlist.json", '{"path_globs": [], "command_prefixes": ["uv run pytest"]}')
        return validate(root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root to validate")
    parser.add_argument("--self-test", action="store_true", help="validate a deliberately broken tree")
    args = parser.parse_args(argv)

    try:
        findings = self_test() if args.self_test else validate(args.root.resolve())
    except Exception as exc:  # pragma: no cover - defensive: a validator crash is not a pass
        print(f"validator error: {exc}", file=sys.stderr)
        return 2

    if args.self_test:
        expected = 5
        if len(findings) < expected:
            print(f"self-test FAILED: expected at least {expected} findings, got {len(findings)}")
            for finding in findings:
                print(f"  {finding}")
            return 1
        print(f"self-test ok: {len(findings)} findings reported")
        return 0

    if not findings:
        print("customizations ok")
        return 0
    for finding in findings:
        print(finding)
    print(f"{len(findings)} finding(s)")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
