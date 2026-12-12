"""The one composition root.

This module is the only place that constructs the per-session object graph.
The GUI (``gui/``), the headless CLIs and the tests all call
:func:`build_service` / :func:`open_session_context` instead of assembling
transports, services or stores themselves; ``tests/unit/test_layer_boundaries.py``
guards that rule.

A session is deliberately cheap: it owns no thread and no loop. The asyncio
loop is shared per window (``gui/async_runner.py``), and the trust store is
shared per application (``config.TrustStore``); a session borrows both. The
recording store is constructed here but opens no file and starts no thread
until the operator starts a recording.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import TrustStore, config_dir
from .defaults import (
    DEFAULT_RECORDING_BATCH_SIZE,
    DEFAULT_RECORDING_FLUSH_INTERVAL_MS,
    DEFAULT_RECORDING_QUEUE_ITEMS,
)
from .models import iso_utc, utc_now
from .opcua.client_service import OpcUaService
from .recording import RecordingStore


def default_recording_path(
    now: datetime | None = None, directory: str | Path | None = None
) -> Path:
    """The default file for one recording segment, under the config directory.

    The name carries the session start time so two recordings never collide;
    the file itself is only created when the operator starts the recording.
    ``directory`` is the operator's configured recording folder — when it is
    empty the recordings folder next to the settings file is used, so the
    setting can never silently point a recording at an unexpected place.
    """
    stamp = iso_utc(now or utc_now() or utc_now()) or ""
    stamp = stamp.replace("-", "").replace(":", "").replace("+00:00", "Z")
    folder = Path(directory) if directory else config_dir() / "recordings"
    return folder / f"recording-{stamp or 'unsynced'}.db"


@dataclass(slots=True)
class SessionContext:
    """The object graph of one independent session.

    The OPC UA service and the recording writer are built here and nowhere
    else. Constructing a context performs no I/O at all: the store resolves
    its path but opens no file, starts no thread and contacts no device.
    """

    service: OpcUaService
    recording: RecordingStore


def build_service(
    trust_store: TrustStore | None = None,
    application_uri: str | None = None,
) -> OpcUaService:
    """Construct the OPC UA service for one session.

    ``trust_store`` is shared across sessions of one application profile; pass
    ``None`` for an isolated in-memory store (tests, one-off CLIs).
    """
    return OpcUaService(trust_store=trust_store, application_uri=application_uri)


def build_recording_store(
    path: str | Path | None = None,
    *,
    session_name: str = "",
    endpoint_url: str = "",
    queue_capacity: int | None = None,
    batch_size: int | None = None,
    flush_interval_ms: float | None = None,
    directory: str | Path | None = None,
) -> RecordingStore:
    """Construct one session's recording writer. Opens no file, starts no thread."""
    return RecordingStore(
        default_recording_path(directory=directory) if path is None else path,
        session_name=session_name,
        endpoint_url=endpoint_url,
        queue_capacity=(
            DEFAULT_RECORDING_QUEUE_ITEMS if queue_capacity is None else int(queue_capacity)
        ),
        batch_size=DEFAULT_RECORDING_BATCH_SIZE if batch_size is None else int(batch_size),
        flush_interval_ms=(
            DEFAULT_RECORDING_FLUSH_INTERVAL_MS if flush_interval_ms is None else float(flush_interval_ms)
        ),
    )


def open_session_context(
    trust_store: TrustStore | None = None,
    application_uri: str | None = None,
    *,
    recording_path: str | Path | None = None,
    recording_directory: str | Path | None = None,
    recording_queue_capacity: int | None = None,
    recording_batch_size: int | None = None,
    recording_flush_interval_ms: float | None = None,
) -> SessionContext:
    """Build the full per-session object graph.

    This is the entry point the GUI and the CLIs use. It performs no network
    I/O and no disk I/O: constructing a context never connects, subscribes,
    sends, or creates a recording file. The ``recording_*`` arguments are the
    persisted settings the writer honours; ``None`` keeps the factory bound.
    """
    return SessionContext(
        service=build_service(trust_store, application_uri),
        recording=build_recording_store(
            recording_path,
            directory=recording_directory,
            queue_capacity=recording_queue_capacity,
            batch_size=recording_batch_size,
            flush_interval_ms=recording_flush_interval_ms,
        ),
    )
