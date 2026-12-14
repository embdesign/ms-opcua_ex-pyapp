"""Retention: manual by default, and a plan before any file is removed.

A recording is the only evidence of what a session saw, so nothing here deletes
anything on its own. The default policy is **off**: with ``enabled=False`` every
file is kept and the plan says so. When age or size limits are explicitly enabled
they produce a *plan* — one decision per file with the reason — and a plan only
becomes a deletion when :func:`apply_retention` is called with the operator's
authorisation.

Planning is pure (it takes file facts and a clock reading). Only
:func:`scan_recordings` and :func:`apply_retention` touch the disk, and both report
what they could not do instead of raising through an operator's action.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

KEEP = "keep"
DELETE = "delete"

#: Reasons a plan can name, so a decision is never "because".
REASON_DISABLED = "retention is off (manual by default)"
REASON_PROTECTED = "in use by this session"
REASON_AGE = "older than the age limit"
REASON_SIZE = "over the size limit (oldest first)"
REASON_RECENT = "within the limits"


@dataclass(frozen=True, slots=True)
class RetentionPolicy:
    """The limits an operator may enable; all of them off by default."""

    enabled: bool = False
    max_age_days: float | None = None
    max_bytes: int | None = None

    @property
    def has_limits(self) -> bool:
        return self.max_age_days is not None or self.max_bytes is not None

    def describe(self) -> str:
        if not self.enabled:
            return "Retention is off: recordings are kept until an operator removes them."
        parts: list[str] = []
        if self.max_age_days is not None:
            parts.append(f"older than {self.max_age_days:g} day(s)")
        if self.max_bytes is not None:
            parts.append(f"a total above {self.max_bytes / 1_048_576:.1f} MiB (oldest first)")
        if not parts:
            return "Retention is enabled, but no age or size limit is set."
        return "Retention would remove recordings " + " and ".join(parts) + "."


@dataclass(frozen=True, slots=True)
class RecordingFile:
    """One file on disk, as plain facts (no handle, no open database)."""

    path: Path
    size_bytes: int
    modified_ns: int


@dataclass(frozen=True, slots=True)
class RetentionDecision:
    """What the plan would do with one file, and why."""

    file: RecordingFile
    action: str
    reason: str

    @property
    def deletes(self) -> bool:
        return self.action == DELETE


@dataclass(frozen=True, slots=True)
class RetentionPlan:
    """Every decision, plus the problems the scan could not resolve."""

    policy: RetentionPolicy
    decisions: tuple[RetentionDecision, ...] = ()
    problems: tuple[str, ...] = ()

    @property
    def deletions(self) -> tuple[RetentionDecision, ...]:
        return tuple(decision for decision in self.decisions if decision.deletes)

    @property
    def kept(self) -> tuple[RetentionDecision, ...]:
        return tuple(decision for decision in self.decisions if not decision.deletes)

    @property
    def freed_bytes(self) -> int:
        return sum(decision.file.size_bytes for decision in self.deletions)

    def describe(self) -> str:
        if not self.decisions and not self.problems:
            return "There is no recording to consider."
        parts = [self.policy.describe()]
        if self.deletions:
            parts.append(
                f"{len(self.deletions)} file(s), {self.freed_bytes / 1_048_576:.1f} MiB, would be "
                "removed"
            )
        else:
            parts.append("No file would be removed")
        parts.append(f"{len(self.kept)} kept")
        if self.problems:
            parts.append(f"{len(self.problems)} problem(s) reported")
        return "; ".join(parts) + "."


@dataclass(frozen=True, slots=True)
class RetentionResult:
    """What a confirmed deletion actually removed."""

    deleted: tuple[Path, ...] = ()
    freed_bytes: int = 0
    problems: tuple[str, ...] = field(default_factory=tuple)

    def describe(self) -> str:
        parts = [f"{len(self.deleted)} file(s) removed, {self.freed_bytes / 1_048_576:.1f} MiB freed"]
        if self.problems:
            parts.append(f"{len(self.problems)} problem(s): " + "; ".join(self.problems))
        return "; ".join(parts) + "."


def scan_recordings(directory: Path | str) -> tuple[list[RecordingFile], list[str]]:
    """Every ``*.db`` file in ``directory`` with its size and modification time.

    A missing directory is not a problem — it means nothing was recorded yet.
    """
    target = Path(directory)
    if not target.exists():
        return [], []
    files: list[RecordingFile] = []
    problems: list[str] = []
    for entry in sorted(target.glob("*.db")):
        try:
            stat = entry.stat()
        except OSError as exc:
            problems.append(f"{entry.name}: {exc}")
            continue
        files.append(
            RecordingFile(path=entry, size_bytes=int(stat.st_size), modified_ns=int(stat.st_mtime_ns))
        )
    return files, problems


def plan_retention(
    files: Iterable[RecordingFile],
    policy: RetentionPolicy,
    now_ns: int,
    *,
    protected: Iterable[Path] = (),
) -> RetentionPlan:
    """Decide per file, in order, and never delete anything here.

    Files named in ``protected`` (a recording a session is writing) are kept with a
    reason, because their size and age say nothing about whether they are still being
    appended to.
    """
    ordered = sorted(files, key=lambda item: (item.modified_ns, str(item.path)))
    active = {Path(item) for item in protected}
    if not policy.enabled or not policy.has_limits:
        return RetentionPlan(
            policy=policy,
            decisions=tuple(
                RetentionDecision(item, KEEP, REASON_DISABLED if not policy.enabled else REASON_RECENT)
                for item in ordered
            ),
        )

    decisions: list[RetentionDecision] = []
    kept: list[RecordingFile] = []
    if policy.max_age_days is not None:
        limit_ns = int(policy.max_age_days * 86_400 * 1_000_000_000)
        for item in ordered:
            if item.path in active:
                decisions.append(RetentionDecision(item, KEEP, REASON_PROTECTED))
                continue
            if now_ns - item.modified_ns > limit_ns:
                decisions.append(RetentionDecision(item, DELETE, REASON_AGE))
            else:
                decisions.append(RetentionDecision(item, KEEP, REASON_RECENT))
                kept.append(item)
    else:
        kept = list(ordered)
        decisions = [RetentionDecision(item, KEEP, REASON_RECENT) for item in ordered]

    if policy.max_bytes is not None:
        total = sum(item.size_bytes for item in kept)
        removable = [item for item in kept if item.path not in active]
        # Oldest first, and only files that were not already removed by the age rule.
        for item in removable:
            if total <= policy.max_bytes:
                break
            decisions = [
                RetentionDecision(item, DELETE, REASON_SIZE)
                if decision.file == item and not decision.deletes
                else decision
                for decision in decisions
            ]
            total -= item.size_bytes

    return RetentionPlan(policy=policy, decisions=tuple(decisions))


def apply_retention(plan: RetentionPlan, *, authorized_by: str) -> RetentionResult:
    """Remove the files the plan names — only those — after an explicit authorisation.

    ``authorized_by`` is the operator action (or document) that asked for this, and
    it may not be empty: a deletion without a named authority is refused.
    """
    if not authorized_by.strip():
        raise ValueError("A retention deletion needs the operator action that authorised it.")
    deleted: list[Path] = []
    freed = 0
    problems: list[str] = []
    for decision in plan.deletions:
        try:
            decision.file.path.unlink()
        except FileNotFoundError:
            problems.append(f"{decision.file.path.name}: already gone")
            continue
        except OSError as exc:
            problems.append(f"{decision.file.path.name}: {exc}")
            continue
        deleted.append(decision.file.path)
        freed += decision.file.size_bytes
    return RetentionResult(deleted=tuple(deleted), freed_bytes=freed, problems=tuple(problems))


__all__ = [
    "DELETE",
    "KEEP",
    "REASON_AGE",
    "REASON_DISABLED",
    "REASON_PROTECTED",
    "REASON_RECENT",
    "REASON_SIZE",
    "RecordingFile",
    "RetentionDecision",
    "RetentionPlan",
    "RetentionPolicy",
    "RetentionResult",
    "apply_retention",
    "plan_retention",
    "scan_recordings",
]
