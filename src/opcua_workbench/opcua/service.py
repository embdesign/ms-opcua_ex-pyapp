"""Per-session composition root.

This is the only place that wires a client, the readers and the session facts
together. Pages and (later) CLIs call :class:`WorkbenchService`; they never touch
an ``asyncua`` object or construct a client themselves.
"""

from __future__ import annotations

import logging

from asyncua import Client

from ..config import ConnectionSettings, TrustStore
from ..defaults import DEFAULT_APPLICATION_URI
from ..errors import ConnectionFailedError, SecurityError
from ..models import (
    AddressSpace,
    BrowseOptions,
    ChildEntry,
    ConnectionInfo,
    DiscoveryResult,
    NamespaceEntry,
    NodeDetails,
    SessionState,
    TraversalConfig,
)
from . import node_reader, traversal
from .client_factory import discover as discover_impl
from .client_factory import fingerprint_of, normalise_url, open_session, safe_disconnect, select_endpoint

_logger = logging.getLogger(__name__)


class WorkbenchService:
    """One session: connect, browse, inspect, disconnect."""

    def __init__(
        self,
        *,
        trust_store: TrustStore | None = None,
        application_uri: str = DEFAULT_APPLICATION_URI,
    ) -> None:
        self.trust_store = trust_store or TrustStore()
        self.application_uri = application_uri
        self._client: Client | None = None
        self._connection: ConnectionInfo | None = None
        self._namespaces: list[NamespaceEntry] = []
        self._namespace_index: dict[int, str] = {}
        self._discovery: DiscoveryResult | None = None
        self._state = SessionState.CLOSED

    # -- facts ------------------------------------------------------------
    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def connection(self) -> ConnectionInfo | None:
        return self._connection

    @property
    def namespaces(self) -> list[NamespaceEntry]:
        return list(self._namespaces)

    @property
    def endpoint_url(self) -> str:
        return self._connection.endpoint_url if self._connection else ""

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._state is SessionState.CONNECTED

    def _require_client(self) -> Client:
        if self._client is None:
            raise ConnectionFailedError("No session is open.")
        return self._client

    # -- lifecycle --------------------------------------------------------
    async def discover(self, endpoint_url: str) -> DiscoveryResult:
        """Read the endpoint list; the result is cached for the next connect."""
        self._state = SessionState.DISCOVERING
        try:
            result = await discover_impl(
                endpoint_url,
                application_uri=self.application_uri,
            )
            self._discovery = result
            return result
        finally:
            self._state = SessionState.CONNECTED if self._client is not None else SessionState.CLOSED

    async def connect(self, settings: ConnectionSettings) -> ConnectionInfo:
        """Validate, discover if needed, select the endpoint explicitly and open."""
        problems = settings.validate(
            require_server_certificate=settings.is_secure,
            require_client_credentials=True,
        )
        if problems:
            raise ConnectionFailedError(" ".join(problems))
        if self._client is not None:
            raise ConnectionFailedError("A session is already open; disconnect it first.")

        self._state = SessionState.CONNECTING
        try:
            url = normalise_url(settings.endpoint_url)
            discovery = self._discovery
            if discovery is None or discovery.endpoint_url != url:
                discovery = await discover_impl(url, application_uri=self.application_uri)
                self._discovery = discovery
            endpoint = select_endpoint(
                discovery.endpoints,
                policy_uri=settings.security_policy_uri,
                mode=settings.security_mode,
            )
            if settings.is_secure:
                self._check_certificate(settings, endpoint.certificate_sha256)
            opened = await open_session(
                settings,
                application_uri=self.application_uri,
                discovery=discovery,
                endpoint=endpoint,
            )
        except Exception:
            self._state = SessionState.CLOSED
            raise

        self._client = opened.client
        self._connection = opened.connection
        self._namespaces = opened.namespaces
        self._namespace_index = opened.namespace_index
        self._state = SessionState.CONNECTED
        return opened.connection

    @staticmethod
    def _check_certificate(settings: ConnectionSettings, advertised: str) -> None:
        approved = settings.server_certificate_der
        if approved is None:
            raise SecurityError(
                "The server certificate has not been approved for this secure endpoint. "
                f"Advertised SHA-256 fingerprint: {advertised or 'not advertised'}."
            )
        if advertised and fingerprint_of(approved) != advertised:
            raise SecurityError(
                "The approved server certificate does not match the one this endpoint advertises "
                f"(approved {fingerprint_of(approved)}, advertised {advertised})."
            )

    async def disconnect(self) -> None:
        client = self._client
        self._client = None
        self._connection = None
        self._namespaces = []
        self._namespace_index = {}
        self._state = SessionState.DISCONNECTING if client is not None else SessionState.CLOSED
        try:
            if client is not None:
                await safe_disconnect(client)
        finally:
            self._state = SessionState.CLOSED

    async def shutdown(self) -> None:
        await self.disconnect()

    # -- reads ------------------------------------------------------------
    async def browse_children(
        self, node_id: str, options: BrowseOptions | None = None
    ) -> list[ChildEntry]:
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await node_reader.browse_children(session, node_id, options)

    async def read_node_details(self, node_id: str) -> NodeDetails:
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await node_reader.read_node_details(session, node_id)

    async def download(
        self,
        config: TraversalConfig,
        *,
        progress: traversal.ProgressCallback | None = None,
        should_stop: traversal.StopCheck | None = None,
    ) -> AddressSpace:
        """Walk the hierarchy within the configured budget (bounded, cancellable)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await traversal.download(
            session,
            config,
            namespaces=self._namespaces,
            endpoint_url=self.endpoint_url,
            progress=progress,
            should_stop=should_stop,
        )


__all__ = ["WorkbenchService"]
