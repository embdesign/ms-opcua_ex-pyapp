"""Small value types shared by discovery, sessions and the GUI."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime


def utc_now() -> datetime:
    """Current time as a timezone-aware UTC datetime (never naive)."""
    return datetime.now(UTC)


def isoformat(value: datetime | None) -> str | None:
    """ISO-8601 text for a timestamp, or ``None`` when there is no fact to state."""
    return None if value is None else value.astimezone(UTC).isoformat()


@dataclass(slots=True)
class NamespaceEntry:
    """One entry of the server namespace array."""

    index: int
    uri: str
    name: str = ""

    def label(self) -> str:
        return f"{self.index}: {self.uri}" if self.uri else str(self.index)
