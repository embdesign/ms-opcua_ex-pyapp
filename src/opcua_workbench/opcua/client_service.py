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
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from asyncua import Client

from ..config import ConnectionSettings, TrustStore, normalize_fingerprint
from ..errors import (
    CertificateApprovalRequiredError,
    CertificateRejectedError,
    ConnectionFailedError,
    InvalidNodeIdError,
    NotConnectedError,
)
from ..logging_setup import register_secret
from ..models import (
    AddressSpace,
    BrowseOptions,
    ChildEntry,
    ConditionRefreshResult,
    ConditionStateSnapshot,
    ConnectionInfo,
    DiscoveryResult,
    EventConfig,
    EventHistoryConfig,
    EventHistoryResult,
    EventSourceInfo,
    EventStart,
    HistoryConfig,
    HistoryResult,
    MonitorConfig,
    MonitoredItemInfo,
    MonitorStart,
    NamespaceEntry,
    NodeDetails,
    ServerDiscoveryResult,
    ServerStatusSnapshot,
    TestConfig,
    TestProgress,
    TestRun,
    TraversalConfig,
    TraversalProgress,
    ValueReadOptions,
    ValueReadResult,
    ValueSnapshot,
)
from .condition_state import read_condition_states as read_condition_states_impl
from .event_service import read_event_history as read_event_history_impl
from .event_session import EventSession
from .history_service import read_history as read_history_impl
from .monitor_session import MonitorSession
from .node_ids import normalise_node_id as _normalise_node_id
from .node_reader import NodeReader
from .nodeset2 import NodeSet2Config, NodeSet2Result, export_nodeset2
from .path_support import PathRequest, PathResolution
from .security import default_application_uri, select_endpoint
from .server_diagnostics import read_server_status
from .session_setup import discover as discover_impl
from .session_setup import discover_servers as discover_servers_impl
from .session_setup import load_namespaces, open_session, safe_disconnect
from .session_setup import normalise_url as _normalise_url
from .test_runner import run_functional_tests
from .traversal import download_address_space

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
        self._monitor = MonitorSession()
        self._events = EventSession()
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
        await self.event_monitor_stop()
        await self.monitor_stop()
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

    # -- server diagnostics ------------------------------------------------
    async def server_status(self) -> ServerStatusSnapshot:
        """One read-only ServerStatus/ServerDiagnostics snapshot.

        Includes this session's live-monitor subscription and items as the
        client sees them; no diagnostic method is called.
        """
        session = self._require_session()
        return await read_server_status(session, monitor=self._monitor)

    # -- raw history (read-only; HistoryUpdate arrives with Phase 5) --------
    async def read_history(self, node_id: Any, config: HistoryConfig) -> HistoryResult:
        """Read raw or one aggregate of one variable; no update and no retry."""
        session = self._require_session()
        return await read_history_impl(session, node_id, config)

    # -- stored events and condition state ---------------------------------
    async def read_event_history(self, node_id: Any, config: EventHistoryConfig) -> EventHistoryResult:
        """Read the stored events of one source node; read-only, one bounded request per page."""
        session = self._require_session()
        return await read_event_history_impl(session, node_id, config)

    async def read_condition_states(self, condition_node_ids: list[Any]) -> ConditionStateSnapshot:
        """Read the state variables of the given condition objects, once.

        Nothing is inferred from an event and nothing is cached: every call reads
        the server's own ``AckedState``/``ConfirmedState``/``EnabledState``/``Retain``
        values again, and a missing state is reported as missing.
        """
        session = self._require_session()
        ids = [_normalise_node_id(node_id) for node_id in condition_node_ids]
        return await read_condition_states_impl(session, ids)

    # -- live monitoring ---------------------------------------------------
    @property
    def is_monitoring(self) -> bool:
        return self._monitor.is_active

    async def start_monitor(
        self,
        node_ids: list[Any],
        config: MonitorConfig,
        *,
        emit: Callable[[Any], None],
    ) -> MonitorStart:
        """Create one data-change subscription for the given NodeIds.

        ``emit`` is called from the asyncio thread for every data-change
        notification (:class:`~..models.MonitorNotification`) and subscription
        status change (:class:`~..models.MonitorStatusEvent`). It must be
        thread-safe; the GUI passes an :class:`AsyncRunner` progress reporter.
        """
        client = self._require_client()
        self._require_session()
        ids = [_normalise_node_id(node_id) for node_id in node_ids]
        if not ids:
            raise InvalidNodeIdError("Add at least one NodeId before starting the monitor.")
        return await self._monitor.start(client, ids, config, emit=emit)

    async def monitor_add(self, node_ids: list[Any]) -> list[MonitoredItemInfo]:
        """Subscribe more nodes to the running monitor subscription."""
        ids = [_normalise_node_id(node_id) for node_id in node_ids]
        return await self._monitor.add(ids)

    async def monitor_remove(self, handles: list[int]) -> None:
        """Delete the given monitored items from the running subscription."""
        await self._monitor.remove(handles)

    async def monitor_stop(self) -> None:
        """Delete the live-monitor subscription; safe to call when none runs."""
        await self._monitor.stop()

    async def monitor_set_mode(self, mode: str) -> str:
        """Apply ``SetMonitoringMode`` (Reporting/Sampling/Disabled) to the monitor."""
        return await self._monitor.set_monitoring_mode(mode)

    async def monitor_apply_intervals(
        self, *, publishing_interval_ms: float, sampling_interval_ms: float
    ) -> tuple[float, list[str]]:
        """Modify the running subscription's publishing and sampling intervals.

        Returns the publishing interval the server revised to and any per-item
        refusal texts; nothing is changed when the monitor is not running.
        """
        return await self._monitor.apply_intervals(
            publishing_interval_ms=publishing_interval_ms,
            sampling_interval_ms=sampling_interval_ms,
        )

    # -- event monitoring --------------------------------------------------
    @property
    def is_monitoring_events(self) -> bool:
        return self._events.is_active

    async def start_event_monitor(
        self,
        source_node_ids: list[Any],
        config: EventConfig,
        *,
        emit: Callable[[Any], None],
    ) -> EventStart:
        """Create one event subscription for the given source nodes.

        ``emit`` is called from the asyncio thread for every event
        (:class:`~..models.EventNotification`) and subscription status change
        (:class:`~..models.MonitorStatusEvent`). It must be thread-safe.
        """
        client = self._require_client()
        self._require_session()
        ids = [_normalise_node_id(node_id) for node_id in source_node_ids]
        if not ids:
            raise InvalidNodeIdError("Add at least one source NodeId before starting event monitoring.")
        return await self._events.start(client, ids, config, emit=emit)

    async def event_monitor_add(self, source_node_ids: list[Any]) -> list[EventSourceInfo]:
        """Listen to events of more source nodes on the running event subscription."""
        ids = [_normalise_node_id(node_id) for node_id in source_node_ids]
        return await self._events.add(ids)

    async def event_monitor_remove(self, handles: list[int]) -> None:
        """Stop listening to the given event sources."""
        await self._events.remove(handles)

    async def event_monitor_stop(self) -> None:
        """Delete the event subscription; safe to call when none runs."""
        await self._events.stop()

    async def refresh_event_conditions(self, *, reference: str = "") -> ConditionRefreshResult:
        """Ask the server to re-publish the retained conditions of the event subscription.

        One ``ConditionRefresh`` method call on the running subscription, sent
        once. It stores nothing, acknowledges nothing and interrupts nothing, so
        it needs no confirmation dialog; the result reports the StatusCode and
        whether the server's RefreshStart/RefreshEnd events were observed.
        """
        self._require_client()
        self._require_session()
        return await self._events.refresh_conditions(reference=reference)

    # -- download ----------------------------------------------------------
    async def download(
        self,
        roots: list[str],
        config: TraversalConfig,
        *,
        progress: Callable[[TraversalProgress], None] | None = None,
    ) -> AddressSpace:
        """Download the address space (or a subtree) under the session's rights.

        The result is a snapshot of what *this session was allowed to browse*:
        bounded, with limits and inaccessible nodes reported rather than hidden.
        """
        session = self._require_session()
        normalised_roots = [_normalise_node_id(root) for root in roots]
        if not normalised_roots:
            raise InvalidNodeIdError("At least one start NodeId is required for a download.")

        return await download_address_space(
            session,
            normalised_roots,
            namespaces=self._namespaces,
            config=config,
            progress=progress,
            connection=self._connection,
            endpoint_url=self._endpoint_url,
        )

    # -- NodeSet2 export ---------------------------------------------------
    async def export_nodeset2(
        self,
        path: str | Path,
        snapshot: AddressSpace,
        config: NodeSet2Config,
        *,
        progress: Callable[[TraversalProgress], None] | None = None,
    ) -> NodeSet2Result:
        """Write a NodeSet2 XML file for a previously downloaded snapshot.

        The exporter re-collects dependencies (parents, type definitions,
        encodings, method arguments) from the live session, so the downloaded
        snapshot does not have to be complete by itself.
        """
        client = self._require_client()
        session = self._require_session()
        return await export_nodeset2(client, snapshot, path, config, session=session, progress=progress)

    # -- functional checks --------------------------------------------------
    async def run_functional_tests(
        self,
        config: TestConfig,
        *,
        progress: Callable[[TestProgress], None] | None = None,
    ) -> TestRun:
        """Run the bounded functional check suite on this session.

        The default checks are read-only; writes and method calls run only when
        ``config.allow_writes`` is enabled and explicit targets are configured.
        The security configuration is never changed. The only disruptive check
        (connection interruption) is opt-in through
        ``config.include_channel_recovery``.
        """
        client = self._require_client()
        self._require_session()

        async def discover_now() -> DiscoveryResult:
            return await self.discover(
                self._endpoint_url,
                request_timeout=config.request_timeout,
                connect_timeout=config.request_timeout,
            )

        return await run_functional_tests(
            client,
            connection=self._connection,
            config=config,
            endpoint_url=self._endpoint_url,
            discover=discover_now,
            progress=progress,
        )

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def normalise_node_id(node_id: Any) -> str:
        return _normalise_node_id(node_id)
