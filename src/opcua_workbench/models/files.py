"""Device-file models: one bounded transfer of an OPC UA ``FileType`` object.

A ``FileType`` object holds no content in an attribute: its file is reached through a
sequence of method calls (``Open``/``Read``/``Write``/``Close``). A **read** stores
nothing on the device and needs no dialog; a **write** is a guarded operation like any
other, so it is previewed first and then sent once behind a named authority.

A read-back is **evidence, not proof**: the first bytes read back after a write say
what the device answered, not that it keeps the file. A timeout is ``outcome_unknown``
and a truncated read says it stopped at the cap instead of looking like the file end.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from .writes import NOT_SENT, OUTCOME_UNKNOWN, REFUSED

DOWNLOADED = "downloaded"
UPLOADED = "uploaded"
INCOMPLETE = "incomplete"

#: Every outcome a device-file transfer can report, in display text.
FILE_OUTCOME_TEXT: dict[str, str] = {
    DOWNLOADED: "read from the device",
    UPLOADED: "written to the device",
    INCOMPLETE: "incomplete (the device's answer could not be used)",
    REFUSED: "refused by the device",
    OUTCOME_UNKNOWN: "outcome unknown (sent, no answer)",
    NOT_SENT: "not sent",
}


class FileOutcome(StrEnum):
    """What happened to one device-file transfer."""

    DOWNLOADED = DOWNLOADED
    UPLOADED = UPLOADED
    INCOMPLETE = INCOMPLETE
    REFUSED = REFUSED
    OUTCOME_UNKNOWN = OUTCOME_UNKNOWN
    NOT_SENT = NOT_SENT

    @property
    def text(self) -> str:
        return FILE_OUTCOME_TEXT[self.value]


def _sentence(parts: list[str]) -> str:
    """One line of parts, ending in exactly one full stop."""
    text = "; ".join(part for part in parts if part)
    return text if text.endswith(".") else text + "."


@dataclass(frozen=True, slots=True)
class DeviceFileRead:
    """What one device-file read produced, or why it produced nothing."""

    node_id: str
    outcome: FileOutcome
    status: str
    data: bytes = b""
    chunks: int = 0
    truncated: bool = False
    max_bytes: int = 0
    sha256: str = ""
    authority: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def read(self) -> bool:
        return self.outcome is FileOutcome.DOWNLOADED

    @property
    def size(self) -> int:
        return len(self.data)

    def text(self) -> str:
        """The content for display; bytes that are not UTF-8 show as replacement characters."""
        return self.data.decode("utf-8", errors="replace")

    def describe(self) -> str:
        head = f"{self.node_id}: {self.outcome.text}"
        if self.status and self.status != self.outcome.text:
            head += f" ({self.status})"
        if not self.read:
            return _sentence([head, *self.notes])
        parts = [head, f"{self.size} byte(s) in {self.chunks} chunk(s)"]
        if self.truncated:
            parts.append(f"stopped at the {self.max_bytes}-byte cap; the file may be longer")
        if self.sha256:
            parts.append(f"sha256 {self.sha256[:16]}…")
        parts.extend(self.notes)
        return _sentence(parts)


@dataclass(frozen=True, slots=True)
class DeviceFileWritePreview:
    """A file write, ready to send or visibly refused.

    ``problem`` is set when nothing may be sent (empty content, over the size cap, or a
    ``FileType`` method the object does not expose); the sender refuses in that case.
    """

    node_id: str
    text: str
    size: int
    sha256: str = ""
    chunk_bytes: int = 0
    max_bytes: int = 0
    read_back_bytes: int = 0
    methods: tuple[str, ...] = ()
    problem: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def can_send(self) -> bool:
        return not self.problem

    def describe(self) -> str:
        head = f"Write {self.size} byte(s) to {self.node_id}"
        if self.problem:
            return f"{head}: {self.problem}"
        detail = (
            f"{head} as {len(self.text)} character(s), sha256 {self.sha256[:16]}…, "
            f"in chunks of at most {self.chunk_bytes} byte(s)"
        )
        if self.read_back_bytes:
            detail += f", then read at most {self.read_back_bytes} byte(s) back"
        if self.methods:
            detail += f" (methods: {', '.join(self.methods)})"
        return detail


@dataclass(frozen=True, slots=True)
class DeviceFileWriteResult:
    """What one device-file write did, with the prefix it read back afterwards."""

    node_id: str
    outcome: FileOutcome
    status: str
    size: int = 0
    chunks: int = 0
    read_back_bytes: int = 0
    read_back_matches: bool | None = None
    authority: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def wrote(self) -> bool:
        return self.outcome is FileOutcome.UPLOADED

    def describe(self) -> str:
        head = f"{self.node_id}: {self.outcome.text}"
        if self.status and self.status != self.outcome.text:
            head += f" ({self.status})"
        parts = [head]
        if self.wrote:
            parts.append(f"{self.size} byte(s) in {self.chunks} chunk(s)")
            if self.read_back_matches is True:
                parts.append(f"the first {self.read_back_bytes} byte(s) read back and equal")
            elif self.read_back_matches is False:
                parts.append(
                    f"the {self.read_back_bytes} byte(s) read back differ from what was sent"
                )
            else:
                parts.append("the file could not be read back")
        parts.extend(self.notes)
        return _sentence(parts)


__all__ = [
    "DOWNLOADED",
    "FILE_OUTCOME_TEXT",
    "INCOMPLETE",
    "UPLOADED",
    "DeviceFileRead",
    "DeviceFileWritePreview",
    "DeviceFileWriteResult",
    "FileOutcome",
]
