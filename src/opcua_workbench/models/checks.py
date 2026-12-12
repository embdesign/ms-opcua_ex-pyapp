"""Read-only functional checks and their result vocabulary.

A check answers one question about the connected server and reports what it saw:
*passed*, *failed* (the server said no, with its StatusCode) or *skipped* (the
prerequisite was not there). Nothing is written, nothing is retried and a check
that cannot decide is skipped rather than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .common import isoformat, utc_now

PASSED = "passed"
FAILED = "failed"
SKIPPED = "skipped"

CHECK_STATUSES = (PASSED, FAILED, SKIPPED)

#: The IDs of the read-only checks, in the order they run.
CHECK_IDS = (
    "env.connection",
    "env.server_status",
    "env.namespace_array",
    "protocol.browse_objects",
    "protocol.read_browse_name",
    "protocol.read_value",
)


@dataclass(slots=True)
class CheckResult:
    """One check outcome; ``detail`` names the evidence (or the refusal)."""

    check_id: str
    title: str
    status: str
    detail: str
    duration_ms: int = 0

    def label(self) -> str:
        return f"{self.check_id}: {self.status}"


@dataclass(slots=True)
class CheckRun:
    """One run of the read-only checks against one endpoint."""

    endpoint_url: str
    results: tuple[CheckResult, ...] = ()
    started_at: datetime = field(default_factory=utc_now)

    def count(self, status: str) -> int:
        return sum(1 for result in self.results if result.status == status)

    def passed(self) -> int:
        return self.count(PASSED)

    def failed(self) -> int:
        return self.count(FAILED)

    def skipped(self) -> int:
        return self.count(SKIPPED)

    def ok(self) -> bool:
        return self.failed() == 0 and self.passed() > 0

    def summary(self) -> str:
        return (
            f"{self.passed()} passed, {self.failed()} failed, {self.skipped()} skipped "
            f"({self.endpoint_url or 'no endpoint'}, {isoformat(self.started_at)})"
        )


__all__ = [
    "CHECK_IDS",
    "CHECK_STATUSES",
    "FAILED",
    "PASSED",
    "SKIPPED",
    "CheckResult",
    "CheckRun",
]
