"""The one composition root.

This module is the only place that constructs the per-session object graph.
The GUI (``gui/``), the headless CLIs and the tests all call
:func:`build_service` instead of assembling transports, services or stores
themselves; ``tests/unit/test_layer_boundaries.py`` guards that rule.

A session is deliberately cheap: it owns no thread and no loop. The asyncio
loop is shared per window (``gui/async_runner.py``), and the trust store is
shared per application (``config.TrustStore``); a session borrows both.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import TrustStore
from .opcua.client_service import OpcUaService


@dataclass(slots=True)
class SessionContext:
    """The object graph of one independent session.

    Phase 1 holds only the OPC UA service. The recording writer (Phase 4) and
    any further per-session collaborator are added as fields here — never
    constructed by a caller.
    """

    service: OpcUaService


def build_service(
    trust_store: TrustStore | None = None,
    application_uri: str | None = None,
) -> OpcUaService:
    """Construct the OPC UA service for one session.

    ``trust_store`` is shared across sessions of one application profile; pass
    ``None`` for an isolated in-memory store (tests, one-off CLIs).
    """
    return OpcUaService(trust_store=trust_store, application_uri=application_uri)


def open_session_context(
    trust_store: TrustStore | None = None,
    application_uri: str | None = None,
) -> SessionContext:
    """Build the full per-session object graph.

    This is the entry point the GUI and the CLIs use. It performs no network
    I/O: constructing a context never connects, subscribes or sends.
    """
    return SessionContext(service=build_service(trust_store, application_uri))
