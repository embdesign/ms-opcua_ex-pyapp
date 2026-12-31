"""Logging with eager secret redaction and a Qt-free in-memory bus.

The GUI log dock observes :class:`LogBus`; nothing in this module imports Qt, so
the redaction and the ring buffer are testable without a display.
"""

from __future__ import annotations

import logging
import re
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock

from .defaults import DEFAULT_LOG_KEEP_ROWS

REDACTED = "***REDACTED***"

#: ``password=…`` / ``token: …`` style leaks that were never registered as secrets.
_PATTERN = re.compile(r"(?i)\b(password|passwd|pwd|token|secret)\b(\s*[=:]\s*)(\S+)")


@dataclass(slots=True)
class LogEntry:
    """One captured log record, already redacted."""

    created: datetime
    level_no: int
    level: str
    logger: str
    message: str

    def line(self) -> str:
        return f"{self.created.astimezone().strftime('%H:%M:%S')} {self.level:<8} {self.message}"


class SecretRedactor:
    """Replaces registered secrets and password-shaped text before it is stored."""

    def __init__(self) -> None:
        self._secrets: set[str] = set()
        self._lock = Lock()

    def register(self, value: str | None) -> None:
        text = str(value or "")
        if len(text) < 4:
            return
        with self._lock:
            self._secrets.add(text)

    def redact(self, text: str) -> str:
        result = str(text)
        with self._lock:
            secrets = sorted(self._secrets, key=len, reverse=True)
        for secret in secrets:
            result = result.replace(secret, REDACTED)
        return _PATTERN.sub(lambda match: f"{match.group(1)}{match.group(2)}{REDACTED}", result)


REDACTOR = SecretRedactor()


def register_secret(value: str | None) -> None:
    REDACTOR.register(value)


def redaction_filter() -> logging.Filter:
    """The eager redaction filter, for a handler this module does not own.

    ``setup_logging()`` installs it on the root logger it configures; a console
    command that configures its own stderr handler (``cli.configure_logging``) asks
    for the same filter here instead of building a second redactor.
    """
    return _RedactionFilter(REDACTOR)


class _RedactionFilter(logging.Filter):
    def __init__(self, redactor: SecretRedactor) -> None:
        super().__init__()
        self._redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - a broken record must not crash logging
            message = str(record.msg)
        record.msg = self._redactor.redact(message)
        record.args = ()
        return True


class LogBus(logging.Handler):
    """Bounded ring buffer plus listeners; thread-safe."""

    def __init__(self, capacity: int = DEFAULT_LOG_KEEP_ROWS) -> None:
        super().__init__()
        self.capacity = max(1, int(capacity))
        self._entries: deque[LogEntry] = deque(maxlen=self.capacity)
        self._listeners: list[Callable[[LogEntry], None]] = []
        self._lock = Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover
            message = str(record.msg)
        entry = LogEntry(
            created=datetime.fromtimestamp(record.created, tz=UTC),
            level_no=record.levelno,
            level=record.levelname,
            logger=record.name,
            message=REDACTOR.redact(message),
        )
        with self._lock:
            self._entries.append(entry)
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(entry)
            except Exception:  # pragma: no cover - a listener must not break logging
                self.handleError(record)

    def subscribe(self, listener: Callable[[LogEntry], None]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def snapshot(self) -> list[LogEntry]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_LOG_BUS: LogBus | None = None


def get_log_bus() -> LogBus:
    global _LOG_BUS
    if _LOG_BUS is None:
        _LOG_BUS = LogBus()
    return _LOG_BUS


def setup_logging(
    level: str | int = "INFO",
    *,
    quiet_libraries: Iterable[str] = ("asyncua",),
    log_bus: LogBus | None = None,
) -> LogBus:
    """Configure the root logger once; returns the bus the GUI observes.

    A supplied ``log_bus`` replaces any other bus, so a window built by a test or
    a second window in the same process receives the records it asked for.
    """
    global _LOG_BUS
    bus = log_bus if log_bus is not None else get_log_bus()
    if log_bus is None:
        _LOG_BUS = bus
    root = logging.getLogger()
    root.setLevel(level if isinstance(level, int) else str(level).upper())

    redaction = _RedactionFilter(REDACTOR)
    if not any(isinstance(item, _RedactionFilter) for item in root.filters):
        root.addFilter(redaction)
    for handler in list(root.handlers):
        if isinstance(handler, LogBus) and handler is not bus:
            root.removeHandler(handler)
    if bus not in root.handlers:
        bus.setFormatter(logging.Formatter("%(message)s"))
        root.addHandler(bus)
    if not any(
        isinstance(item, logging.StreamHandler) and not isinstance(item, LogBus)
        for item in root.handlers
    ):
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s"))
        stream.addFilter(redaction)
        root.addHandler(stream)

    for name in quiet_libraries:
        logging.getLogger(name).setLevel(logging.WARNING)
    return bus
