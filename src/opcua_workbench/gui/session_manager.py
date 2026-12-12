"""Owns the sessions of this window.

One ``AsyncRunner`` and one ``TrustStore`` are shared; each session gets its own
service. Phase 1 activates one session at a time; the manager already holds a list
so side-by-side sessions do not need a redesign.
"""

from __future__ import annotations

import contextlib
import logging

from PySide6.QtCore import QObject, Signal

from ..config import TrustStore
from ..defaults import DEFAULT_APPLICATION_URI
from ..opcua import WorkbenchService
from .async_runner import AsyncRunner
from .session_context import SessionContext

_logger = logging.getLogger(__name__)


class SessionManager(QObject):
    """Creates, tracks and shuts down sessions."""

    active_changed = Signal(object)  # SessionContext | None

    def __init__(
        self,
        *,
        runner: AsyncRunner,
        trust_store: TrustStore,
        application_uri: str = DEFAULT_APPLICATION_URI,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._trust_store = trust_store
        self._application_uri = application_uri
        self._sessions: list[SessionContext] = []
        self._active: SessionContext | None = None
        self._counter = 0

    @property
    def sessions(self) -> list[SessionContext]:
        return list(self._sessions)

    @property
    def active(self) -> SessionContext | None:
        return self._active

    @property
    def trust_store(self) -> TrustStore:
        return self._trust_store

    def create_session(self, name: str | None = None) -> SessionContext:
        self._counter += 1
        session_id = f"session-{self._counter}"
        service = WorkbenchService(
            trust_store=self._trust_store,
            application_uri=self._application_uri,
        )
        context = SessionContext(session_id, service, self)
        context.setObjectName(name or f"Session {self._counter}")
        self._sessions.append(context)
        if self._active is None:
            self.activate(context)
        return context

    def activate(self, context: SessionContext | None) -> None:
        if context is not None and context not in self._sessions:
            return
        self._active = context
        self.active_changed.emit(context)

    def remove(self, context: SessionContext) -> None:
        if context in self._sessions:
            self._sessions.remove(context)
        if self._active is context:
            self.activate(self._sessions[0] if self._sessions else None)
        context.deleteLater()

    def shutdown(self) -> None:
        """Release every session on the worker loop before the loop stops."""
        for context in list(self._sessions):
            try:
                self._runner.run_until_complete(context.service.shutdown, timeout=6.0)
            except Exception as exc:  # pragma: no cover - best effort on exit
                _logger.warning("Closing %s on exit reported: %s", context.session_id, exc)
            with contextlib.suppress(Exception):
                context.service = None  # type: ignore[assignment]
        self._sessions.clear()
        self._active = None
