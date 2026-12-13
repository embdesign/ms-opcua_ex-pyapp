"""Context binding for a page: one session, or whichever session is active.

A page created for one session keeps that context for its whole life; a page
created without one follows ``SessionManager.active_changed``. Neither path
connects, subscribes or sends anything.
"""

from __future__ import annotations

from typing import Any

from ..session_context import SessionContext
from ..session_manager import SessionManager


def bind_context(page: Any, manager: SessionManager, context: SessionContext | None) -> None:
    """Bind ``page`` to ``context`` or make it follow the active session."""
    if context is not None:
        page.set_context(context)
        return
    manager.active_changed.connect(page.set_context)
    page.set_context(manager.active)


__all__ = ["bind_context"]
