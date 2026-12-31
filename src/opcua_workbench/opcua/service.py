"""Per-session composition root.

This is the only place that wires a client, the readers and the session facts
together. Pages and (later) CLIs call :class:`WorkbenchService`; they never touch
an ``asyncua`` object or construct a client themselves.
"""

from __future__ import annotations

import logging

from asyncua import Client

from ..config import ConnectionSettings, TrustStore
from ..defaults import (
    DEFAULT_APPLICATION_URI,
    DEFAULT_FILE_CHUNK_BYTES,
    DEFAULT_FILE_TRANSFER_BYTES,
)
from ..errors import ConnectionFailedError, SecurityError, SequenceError
from ..models import (
    AddressSpace,
    BrowseOptions,
    CallPreview,
    CallResult,
    CheckRun,
    ChildEntry,
    ConditionState,
    ConnectionInfo,
    DeviceFileRead,
    DeviceFileWritePreview,
    DeviceFileWriteResult,
    DiscoveryResult,
    EventConfig,
    HistoryQuery,
    HistoryResult,
    MetadataPreview,
    MetadataResult,
    MonitorConfig,
    MonitoredItem,
    NamespaceEntry,
    NodeAddPreview,
    NodeAddResult,
    NodeDeletePreview,
    NodeDeleteResult,
    NodeDetails,
    RestorePreview,
    ServerStatusSnapshot,
    SessionState,
    TraversalConfig,
    WriteAuthority,
    WritePreview,
    WriteResult,
)
from ..sequence_document import SequenceDocument
from . import (
    checks,
    condition_state,
    diagnostics,
    file_transfer,
    history_service,
    node_management,
    node_reader,
    sequence_runner,
    traversal,
    write_service,
)
from .client_factory import discover as discover_impl
from .client_factory import fingerprint_of, normalise_url, open_session, safe_disconnect, select_endpoint
from .event_session import EventCallback, LiveEvents
from .monitor_session import LiveMonitor, SampleCallback
from .sequence_runner import SequenceRun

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
        self._monitor: LiveMonitor | None = None
        self._events: LiveEvents | None = None
        self._sequence_running = False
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
        await self.stop_monitor()
        await self.stop_events()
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

    async def read_server_status(self) -> ServerStatusSnapshot:
        """Read the standard ServerStatus/BuildInfo/OperationLimits nodes once."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await diagnostics.read_server_status(session, endpoint_url=self.endpoint_url)

    async def read_condition_states(self, node_ids: list[str]) -> list[ConditionState]:
        """Read the condition state of each node once; this never tracks or writes."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await condition_state.read_condition_states(session, node_ids)

    async def read_history(self, node_id: str, query: HistoryQuery) -> HistoryResult:
        """Read raw history once; the page decides when, this never polls."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await history_service.read_history(session, node_id, query)

    # -- the one write path -----------------------------------------------
    async def write_preview(self, node_id: str, value_text: str) -> WritePreview:
        """Type a value for a node and show what would be sent (sends nothing)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await write_service.prepare_write(session, node_id, value_text)

    async def write_node_value(
        self, preview: WritePreview, *, authorization: WriteAuthority
    ) -> WriteResult:
        """Send one prepared value once and read it back (no retry, no rollback)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await write_service.send_prepared_write(
            session, preview, authorization=authorization
        )

    async def metadata_write_preview(
        self, node_id: str, attribute: str, text: str
    ) -> MetadataPreview:
        """Read one metadata attribute and type the new text (sends nothing)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await write_service.prepare_metadata_write(session, node_id, attribute, text)

    async def write_node_metadata(
        self, preview: MetadataPreview, *, authorization: WriteAuthority
    ) -> MetadataResult:
        """Send one prepared metadata Write once and read the attribute back."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await write_service.send_prepared_metadata_write(
            session, preview, authorization=authorization
        )

    async def restore_preview(
        self, node_id: str, previous_text: str, *, previous_source: str = ""
    ) -> RestorePreview:
        """Type a value this client read before a write again (reads once, sends nothing)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await write_service.prepare_restore(
            session, node_id, previous_text, previous_source=previous_source
        )

    async def restore_node_value(
        self, preview: RestorePreview, *, authorization: WriteAuthority
    ) -> WriteResult:
        """Send one prepared restore through the one write path and read it back."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await write_service.send_prepared_write(
            session, preview.write, authorization=authorization
        )

    async def call_preview(
        self, object_id: str, method_id: str, arguments: list[str] | None = None
    ) -> CallPreview:
        """Type an argument list for one method and show it (calls nothing)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await write_service.prepare_call(session, object_id, method_id, arguments or [])

    async def invoke_method(
        self, preview: CallPreview, *, authorization: WriteAuthority
    ) -> CallResult:
        """Invoke one method once with the previewed arguments (no retry)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await write_service.send_prepared_call(
            session, preview, authorization=authorization
        )

    # -- device files (OPC UA Part 20 FileType) ----------------------------
    async def read_device_file(
        self,
        object_id: str,
        *,
        max_bytes: int = DEFAULT_FILE_TRANSFER_BYTES,
        chunk_bytes: int = DEFAULT_FILE_CHUNK_BYTES,
    ) -> DeviceFileRead:
        """Read one FileType object once, bounded; a read stores nothing on the device."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await file_transfer.read_device_file(
            session, object_id, max_bytes=max_bytes, chunk_bytes=chunk_bytes
        )

    async def file_write_preview(
        self,
        object_id: str,
        text: str,
        *,
        chunk_bytes: int = DEFAULT_FILE_CHUNK_BYTES,
    ) -> DeviceFileWritePreview:
        """Resolve the object's FileType methods and type the content (sends nothing)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await file_transfer.prepare_file_write(
            session, object_id, text, chunk_bytes=chunk_bytes
        )

    async def write_device_file(
        self, preview: DeviceFileWritePreview, *, authorization: WriteAuthority
    ) -> DeviceFileWriteResult:
        """Write one prepared file once and read a bounded prefix back (never retried)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await file_transfer.send_prepared_file_write(
            session, preview, authorization=authorization
        )

    # -- node management (the same guarded vocabulary) ---------------------
    async def node_add_preview(
        self,
        *,
        parent_id: str,
        browse_name: str,
        node_class: str = "Object",
        requested_id: str = "",
        data_type_name: str = "Double",
        value_text: str = "",
    ) -> NodeAddPreview:
        """Validate one candidate node against the parent (reads only, sends nothing)."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await node_management.prepare_add_node(
            session,
            parent_id=parent_id,
            browse_name=browse_name,
            node_class=node_class,
            requested_id=requested_id,
            data_type_name=data_type_name,
            value_text=value_text,
        )

    async def add_node(
        self, preview: NodeAddPreview, *, authorization: WriteAuthority
    ) -> NodeAddResult:
        """Send one prepared AddNodes item once and read the added node back."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await node_management.send_prepared_add(
            session, preview, authorization=authorization
        )

    async def node_delete_preview(self, node_id: str) -> NodeDeletePreview:
        """Read one node and its children once; sends nothing."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await node_management.prepare_delete_node(session, node_id)

    async def delete_node(
        self, preview: NodeDeletePreview, *, authorization: WriteAuthority
    ) -> NodeDeleteResult:
        """Send one prepared DeleteNodes item once and read the node back."""
        client = self._require_client()
        session = getattr(client.uaclient, "session", None)
        if session is None:
            raise ConnectionFailedError("The session is not open on the client.")
        return await node_management.send_prepared_delete(
            session, preview, authorization=authorization
        )

    async def run_sequence(
        self,
        document: SequenceDocument,
        *,
        values: dict[str, str] | None = None,
        authorization: WriteAuthority,
    ) -> SequenceRun:
        """Run one sequence document once; a second concurrent run is refused."""
        if self._sequence_running:
            raise SequenceError(
                "A sequence is already running in this session; wait for it to finish."
            )
        self._sequence_running = True
        try:
            return await sequence_runner.run_sequence(
                self, document, values=values, authorization=authorization
            )
        finally:
            self._sequence_running = False

    async def run_checks(self) -> CheckRun:
        """Run the read-only functional checks once (no write, no retry)."""
        client = self._client
        session = getattr(getattr(client, "uaclient", None), "session", None)
        return await checks.run_checks(session, self._connection, self._namespaces)

    # -- monitoring -------------------------------------------------------
    @property
    def monitor_active(self) -> bool:
        return self._monitor is not None and self._monitor.is_active

    async def start_monitor(
        self, node_ids: list[str], config: MonitorConfig, emit: SampleCallback
    ) -> list[MonitoredItem]:
        """Start the one user-started subscription; refuses a second one."""
        if self.monitor_active:
            raise ConnectionFailedError("A monitor is already running; stop it first.")
        client = self._require_client()
        monitor = LiveMonitor(emit)
        items = await monitor.start(client, node_ids, config)
        self._monitor = monitor
        return items

    async def monitor_add(self, node_ids: list[str], config: MonitorConfig) -> list[MonitoredItem]:
        client = self._require_client()
        if self._monitor is None or not self._monitor.is_active:
            raise ConnectionFailedError("No monitor is running.")
        return await self._monitor.add(client, node_ids, config)

    async def stop_monitor(self) -> None:
        monitor = self._monitor
        self._monitor = None
        if monitor is not None:
            await monitor.stop()

    # -- events -----------------------------------------------------------
    @property
    def events_active(self) -> bool:
        return self._events is not None and self._events.is_active

    async def start_events(
        self, source_node_id: str, config: EventConfig, emit: EventCallback
    ) -> str:
        """Start the one event subscription of this session; refuses a second one."""
        if self.events_active:
            raise ConnectionFailedError("An event subscription is already running; stop it first.")
        client = self._require_client()
        events = LiveEvents(emit)
        watched = await events.start(client, source_node_id, config)
        self._events = events
        return watched

    async def stop_events(self) -> None:
        events = self._events
        self._events = None
        if events is not None:
            await events.stop()


__all__ = ["WorkbenchService"]
