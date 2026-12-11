"""High-level async OPC UA client service.

This is the only module in the application that owns an ``asyncua.Client``
instance; the instance itself is built by :mod:`opcua.session_setup`, the one
client factory. The GUI never touches asyncua objects: it submits coroutines to
the asyncio thread and receives plain model objects back.

Design notes
------------
* Discovery runs on a temporary ``SecurityPolicyNone`` secure channel
  (socket + Hello + OpenSecureChannel), exactly like asyncua's own
  ``connect_and_get_server_endpoints()`` helper, but explicit so the channel and
  socket are always closed.
* A secure connection never lets asyncua fetch the server certificate on its own.
  The operator-approved DER certificate is passed to ``set_security``.
* Only the requested (policy, mode) pair is used. If the server does not advertise
  it, :class:`EndpointNotAdvertisedError` is raised; there is no fallback to a
  weaker configuration.

This façade is deliberately narrow: it carries the read-only vertical slice
(discovery, connect, browse, inspect, read). Every later capability arrives as a
delegation to its own collaborator module, never as a second implementation here.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable
from typing import Any

from asyncua import Client

from ..config import ConnectionSettings, TrustStore, normalize_fingerprint
from ..errors import (
    CertificateApprovalRequiredError,
    CertificateRejectedError,
    ConnectionFailedError,
    NotConnectedError,
)
from ..logging_setup import register_secret
from ..models import (
    BrowseOptions,
    ChildEntry,
    ConnectionInfo,
    DiscoveryResult,
    NamespaceEntry,
    NodeDetails,
    ServerDiscoveryResult,
    ValueReadOptions,
    ValueReadResult,
    ValueSnapshot,
)
from .node_ids import normalise_node_id as _normalise_node_id
from .node_reader import NodeReader
from .path_support import PathRequest, PathResolution
from .security import default_application_uri, select_endpoint
from .session_setup import discover as discover_impl
from .session_setup import discover_servers as discover_servers_impl
from .session_setup import load_namespaces, open_session, safe_disconnect
from .session_setup import normalise_url as _normalise_url

_logger = logging.getLogger(__name__)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class OpcUaService:
    """Owns the asyncua client and exposes coarse-grained operations."""

    def __init__(self, trust_store: TrustStore | None = None, application_uri: str | None = None) -> None:
        self.trust_store = trust_store if trust_store is not None else TrustStore()
        self._application_uri = application_uri or default_application_uri()
        self._client: Client | None = None
        self._connection: ConnectionInfo | None = None
        self._discovery: DiscoveryResult | None = None
        self._namespaces: list[NamespaceEntry] = []
        self._namespace_index: dict[int, str] = {}
        self._reader = NodeReader(self._require_session, lambda: self._namespace_index)
        self._endpoint_url: str = ""

    # -- state -------------------------------------------------------------
    @property
    def application_uri(self) -> str:
        return self._application_uri

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._connection is not None

    @property
    def connection(self) -> ConnectionInfo | None:
        return self._connection

    @property
    def discovery(self) -> DiscoveryResult | None:
        return self._discovery

    @property
    def namespaces(self) -> list[NamespaceEntry]:
        return list(self._namespaces)

    @property
    def endpoint_url(self) -> str:
        """The remembered endpoint URL. Immutable between connects, so reading it is safe."""
        return self._endpoint_url

    def _require_client(self) -> Client:
        if self._client is None:
            raise NotConnectedError("No active OPC UA session. Connect to a server first.")
        return self._client

    def _require_session(self) -> Any:
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise NotConnectedError("No active OPC UA session. Connect to a server first.")
        return session

    async def connection_state(self) -> str:
        """Current asyncua connection state as a short string (for diagnostics)."""
        if self._client is None:
            return "disconnected"
        try:
            return str(self._client.state.value)
        except Exception:  # pragma: no cover - defensive
            return "unknown"

    async def connection_snapshot(self) -> ConnectionInfo | None:
        """Return the current connection info from inside the loop thread.

        The GUI must not read service attributes directly: keeping all access in
        the asyncio thread avoids unsynchronised cross-thread reads.
        """
        return self._connection

    # -- discovery ---------------------------------------------------------
    async def discover(
        self,
        endpoint_url: str,
        *,
        request_timeout: float = 10.0,
        connect_timeout: float | None = None,
    ) -> DiscoveryResult:
        """Read the advertised endpoint list without authenticating.

        Uses a temporary SecurityPolicyNone secure channel: GetEndpoints is a
        channel-level service and requires no session or trusted certificate.
        """
        discovery = await discover_impl(
            endpoint_url,
            application_uri=self._application_uri,
            request_timeout=request_timeout,
            connect_timeout=connect_timeout,
        )
        self._discovery = discovery
        return discovery

    async def discover_servers(
        self,
        discovery_url: str,
        *,
        server_uris: Iterable[str] = (),
        request_timeout: float = 10.0,
        connect_timeout: float | None = None,
    ) -> ServerDiscoveryResult:
        """Ask a discovery endpoint which servers it knows about (FindServers).

        FindServers is a channel-level service: it needs no session, no identity
        and no trust decision, so a temporary SecurityPolicyNone channel is used
        and closed again. ``server_uris`` filters on the application-URI prefix;
        an empty filter returns every known application.
        """
        return await discover_servers_impl(
            discovery_url,
            application_uri=self._application_uri,
            server_uris=server_uris,
            request_timeout=request_timeout,
            connect_timeout=connect_timeout,
        )

    # -- connect / disconnect ---------------------------------------------
    async def connect(self, settings: ConnectionSettings) -> ConnectionInfo:
        """Establish a session using exactly the requested security configuration."""
        problems = settings.validate()
        if problems:
            raise ConnectionFailedError(" ".join(problems))

        url = _normalise_url(settings.endpoint_url)

        # Register secrets so that no log record can ever contain them.
        register_secret(settings.password)
        register_secret(settings.private_key_password)

        discovery = self._discovery
        if discovery is None or discovery.endpoint_url != url:
            discovery = await self.discover(
                url,
                request_timeout=settings.request_timeout,
                connect_timeout=settings.connect_timeout,
            )

        # Raises EndpointNotAdvertisedError instead of downgrading.
        endpoint = select_endpoint(discovery.endpoints, settings.security_policy_uri, settings.security_mode)

        if settings.is_secure:
            if settings.server_certificate_der is None:
                raise CertificateApprovalRequiredError(
                    "The server certificate must be reviewed and approved before a secure connection is opened."
                )
            approved = _sha256_hex(settings.server_certificate_der)
            advertised = endpoint.certificate_sha256
            if advertised and normalize_fingerprint(advertised) != approved:
                raise CertificateRejectedError(
                    "The certificate advertised by the server changed since it was approved "
                    f"(approved {approved[:16]}..., now {advertised[:16]}...). "
                    "Review the new certificate before connecting."
                )

        await self.disconnect()
        opened = await open_session(
            settings,
            application_uri=self._application_uri,
            discovery=discovery,
            endpoint=endpoint,
        )
        self._client = opened.client
        self._endpoint_url = url
        self._discovery = discovery
        self._namespaces = opened.namespaces
        self._namespace_index = opened.namespace_index
        self._connection = opened.connection
        return self._connection

    async def disconnect(self) -> None:
        client = self._client
        self._client = None
        self._connection = None
        self._namespaces = []
        self._namespace_index = {}
        if client is None:
            return
        await safe_disconnect(client)

    async def shutdown(self) -> None:
        """Release the session and client resources."""
        await self.disconnect()

    # -- namespaces --------------------------------------------------------
    async def refresh_namespaces(self) -> list[NamespaceEntry]:
        client = self._require_client()
        namespaces, index = await load_namespaces(client)
        self._namespaces = namespaces
        self._namespace_index = index
        if self._connection is not None:
            self._connection.namespaces = namespaces
        return namespaces

    # -- browse and read (delegated to NodeReader) -------------------------
    async def browse_children(
        self, node_id: Any, *, follow_subtypes: bool = True, options: BrowseOptions | None = None
    ) -> list[ChildEntry]:
        return await self._reader.browse_children(node_id, follow_subtypes=follow_subtypes, options=options)

    async def resolve_browse_paths(self, requests: list[PathRequest]) -> list[PathResolution]:
        return await self._reader.resolve_browse_paths(requests)

    async def read_node_details(self, node_id: Any) -> NodeDetails:
        return await self._reader.read_node_details(node_id)

    async def read_value(self, node_id: Any) -> ValueSnapshot:
        return await self._reader.read_value(node_id)

    async def read_value_with_options(self, node_id: Any, options: ValueReadOptions) -> ValueReadResult:
        return await self._reader.read_value_with_options(node_id, options)

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def normalise_node_id(node_id: Any) -> str:
        return _normalise_node_id(node_id)
