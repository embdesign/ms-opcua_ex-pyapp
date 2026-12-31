"""Device files (OPC UA Part 20 ``FileType``): one bounded, chunked transfer.

Every device-file transfer in this application goes through this module. A
``FileType`` object stores no content in an attribute, so a transfer is a *sequence* of
method calls: ``Open`` → ``Read``/``Write`` → ``Close``. Each call is prepared by
:func:`write_service.prepare_call` (so the arguments are typed from the server's own
``InputArguments``) and sent by :func:`write_service.send_prepared_call`, so it takes a
:class:`~opcua_workbench.models.WriteAuthority`, is sent exactly once and is never
retried here.

The rules this module keeps:

* **Methods come from the object itself.** ``Open``/``Read``/``Write``/``Close`` are
  resolved from the object's own children by browse name; no standard ``FileType``
  NodeId is assumed for an instance, and a missing method is named before anything is
  sent.
* **Bounded before the first call.** The total size and one chunk are capped in
  ``defaults.py``; a read that reaches the cap is reported as truncated instead of
  pretending the file ended.
* **``Close`` in a ``finally``.** A failed, refused or cancelled transfer still attempts
  to close the handle; there is no resume and no retry.
* **Read-back is evidence.** A write reads a bounded prefix back and compares it; it
  never claims that the device kept the file. A timeout is ``outcome_unknown``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any

from asyncua import ua

from ..defaults import (
    DEFAULT_FILE_CHUNK_BYTES,
    DEFAULT_FILE_TRANSFER_BYTES,
    MAX_FILE_CHUNK_BYTES,
    MAX_FILE_READ_BACK_BYTES,
    MAX_FILE_TRANSFER_BYTES,
)
from ..errors import FileTransferError, InvalidNodeIdError
from ..models import (
    CallOutcome,
    CallResult,
    DeviceFileRead,
    DeviceFileWritePreview,
    DeviceFileWriteResult,
    FileOutcome,
    WriteAuthority,
)
from . import write_service
from .node_reader import browse_children, parse_node_id

_logger = logging.getLogger(__name__)

#: The ``FileType`` methods a transfer resolves below one object.
FILE_METHOD_NAMES: tuple[str, ...] = ("Open", "Read", "Write", "Close")

#: The authority source a read names: a read stores nothing, so it needs no dialog,
#: but a method call is never sent anonymously.
READ_AUTHORITY_SOURCE = "device-file-read"


def _open_mode(*modes: Any) -> int:
    """The ``Open`` mode argument as the installed asyncua defines it.

    ``ua.OpenFileMode`` is an enum of *values* (Read = 1, Write = 2, EraseExisting = 4,
    Append = 8), so a combined mode is the bitwise OR of those values. Verified in
    ``docs/api-verification.md``.
    """
    combined = 0
    for mode in modes:
        combined |= int(mode.value)
    return combined


OPEN_MODE_READ = _open_mode(ua.OpenFileMode.Read)
OPEN_MODE_WRITE = _open_mode(ua.OpenFileMode.Write, ua.OpenFileMode.EraseExisting)


@dataclass(frozen=True, slots=True)
class FileMethods:
    """The ``FileType`` methods found below one object, by browse name."""

    object_id: str
    methods: dict[str, str] = field(default_factory=dict)
    missing: tuple[str, ...] = ()

    def has(self, name: str) -> bool:
        return name in self.methods

    def names(self) -> tuple[str, ...]:
        return tuple(name for name in FILE_METHOD_NAMES if name in self.methods)

    def require(self, *names: str) -> None:
        absent = [name for name in names if name not in self.methods]
        if absent:
            raise FileTransferError(
                f"{self.object_id} exposes no FileType method {', '.join(absent)}; nothing was "
                f"sent. Found: {', '.join(self.names()) or 'none'}."
            )


async def resolve_file_methods(session: Any, object_id: str) -> FileMethods:
    """Find ``Open``/``Read``/``Write``/``Close`` below one object by browse name.

    A ``FileType`` instance has its own method NodeIds, so the standard ``FileType_Open``
    identifiers are never used: the object is asked for its Method children.
    """
    text = str(object_id or "").strip()
    try:
        parse_node_id(text)
    except InvalidNodeIdError as exc:
        raise FileTransferError(str(exc)) from exc
    try:
        children = await browse_children(session, text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        raise FileTransferError(
            f"The components of {text or 'the object'} could not be browsed: {exc}"
        ) from exc
    found: dict[str, str] = {}
    missing: list[str] = []
    for name in FILE_METHOD_NAMES:
        match = next(
            (
                child
                for child in children
                if child.browse_name.split(":")[-1] == name and child.node_class == "Method"
            ),
            None,
        )
        if match is None:
            missing.append(name)
        else:
            found[name] = match.node_id
    return FileMethods(object_id=text, methods=found, missing=tuple(missing))


@dataclass(slots=True)
class _Downloaded:
    """What one bounded ``Open``/``Read``…/``Close`` sequence produced."""

    data: bytes = b""
    chunks: int = 0
    truncated: bool = False
    outcome: FileOutcome = FileOutcome.DOWNLOADED
    status: str = "Good"
    notes: list[str] = field(default_factory=list)


def _caps(max_bytes: int, chunk_bytes: int) -> tuple[int, int]:
    """Clamp one transfer's total and chunk size to the configured bounds."""
    total = min(MAX_FILE_TRANSFER_BYTES, max(1, int(max_bytes)))
    chunk = min(MAX_FILE_CHUNK_BYTES, max(1, int(chunk_bytes)))
    return total, min(chunk, total)


def _outcome_of(call: CallResult) -> FileOutcome:
    """A method call that did not return Good, as a file-transfer outcome."""
    if call.outcome is CallOutcome.OUTCOME_UNKNOWN:
        return FileOutcome.OUTCOME_UNKNOWN
    if call.outcome is CallOutcome.NOT_SENT:
        return FileOutcome.NOT_SENT
    return FileOutcome.REFUSED


def _handle_of(call: CallResult) -> int | None:
    """The file handle an ``Open`` answered, or ``None`` when it answered nothing usable."""
    if not call.output_payloads:
        return None
    payload = call.output_payloads[0]
    if isinstance(payload, bool) or not isinstance(payload, int):
        return None
    return int(payload)


def _bytes_of(call: CallResult) -> tuple[bytes | None, str]:
    """A ``Read`` answer as bytes, or the reason it could not be used."""
    if not call.output_payloads:
        return b"", ""
    payload = call.output_payloads[0]
    if payload is None:
        return b"", ""
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload), ""
    return None, f"Read answered {type(payload).__name__} where a ByteString was expected"


async def _step(
    session: Any,
    methods: FileMethods,
    name: str,
    arguments: list[str],
    *,
    authorization: WriteAuthority,
) -> tuple[CallResult | None, str]:
    """Prepare and send exactly one ``FileType`` method call.

    A call that cannot even be prepared is reported instead of sent; a cancellation
    propagates so the caller can record the transfer as unknown.
    """
    method_id = methods.methods[name]
    try:
        prepared = await write_service.prepare_call(
            session, methods.object_id, method_id, arguments
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return None, f"{name} could not be prepared ({exc})"
    if not prepared.can_send:
        return None, f"{name} was not called: {prepared.problem}"
    result = await write_service.send_prepared_call(
        session, prepared, authorization=authorization
    )
    return result, ""


async def _close_quietly(
    session: Any,
    methods: FileMethods,
    handle: int,
    authorization: WriteAuthority,
) -> str:
    """Best-effort ``Close``; a failed close is reported, never raised over the result."""
    if not methods.has("Close"):
        return "the object exposes no Close method; the file handle was not closed"
    try:
        result, problem = await _step(
            session, methods, "Close", [str(handle)], authorization=authorization
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # teardown of a transfer that has already ended
        _logger.warning("Closing the file handle %s on %s failed: %s", handle, methods.object_id, exc)
        return f"Close failed ({exc}); the file handle was not closed cleanly"
    if result is None:
        return f"Close was not sent: {problem}"
    if not result.called:
        return f"Close returned {result.status}; the file handle was not closed cleanly"
    return ""


async def _download(
    session: Any,
    methods: FileMethods,
    *,
    max_bytes: int,
    chunk_bytes: int,
    authorization: WriteAuthority,
) -> _Downloaded:
    """One bounded ``Open``/``Read``…/``Close`` sequence; never retried."""
    outcome = _Downloaded()
    buffer = bytearray()
    handle: int | None = None
    try:
        opened, problem = await _step(
            session, methods, "Open", [str(OPEN_MODE_READ)], authorization=authorization
        )
        if opened is None:
            outcome.outcome = FileOutcome.NOT_SENT
            outcome.status = "not sent"
            outcome.notes.append(problem)
            return outcome
        if not opened.called:
            outcome.outcome = _outcome_of(opened)
            outcome.status = opened.status
            outcome.notes.append(f"Open returned {opened.status}; nothing was read")
            return outcome
        handle = _handle_of(opened)
        if handle is None:
            outcome.outcome = FileOutcome.INCOMPLETE
            outcome.status = opened.status
            outcome.notes.append(
                "the device accepted Open but returned no usable file handle; nothing was read"
            )
            return outcome
        while True:
            remaining = max_bytes - len(buffer)
            if remaining <= 0:
                outcome.truncated = True
                break
            call, problem = await _step(
                session,
                methods,
                "Read",
                [str(handle), str(min(chunk_bytes, remaining))],
                authorization=authorization,
            )
            if call is None:
                outcome.outcome = (
                    FileOutcome.OUTCOME_UNKNOWN if outcome.chunks else FileOutcome.NOT_SENT
                )
                outcome.status = "not sent"
                outcome.notes.append(problem)
                break
            if not call.called:
                outcome.outcome = _outcome_of(call)
                outcome.status = call.status
                outcome.notes.append(
                    f"Read returned {call.status} after {outcome.chunks} chunk(s) had arrived"
                )
                break
            piece, problem = _bytes_of(call)
            if piece is None:
                outcome.outcome = FileOutcome.INCOMPLETE
                outcome.status = "unexpected answer"
                outcome.notes.append(problem)
                break
            if not piece:
                break
            if len(piece) > remaining:
                piece = piece[:remaining]
                outcome.notes.append(
                    "the device answered more bytes than requested; the read stopped at the cap"
                )
            buffer.extend(piece)
            outcome.chunks += 1
    finally:
        if handle is not None:
            close_note = await _close_quietly(session, methods, handle, authorization)
            if close_note:
                outcome.notes.append(close_note)
    outcome.data = bytes(buffer)
    return outcome


async def read_device_file(
    session: Any,
    object_id: str,
    *,
    max_bytes: int = DEFAULT_FILE_TRANSFER_BYTES,
    chunk_bytes: int = DEFAULT_FILE_CHUNK_BYTES,
) -> DeviceFileRead:
    """Read one device file, bounded by ``max_bytes``; stores nothing on the device.

    ``Open`` is sent in ``Read`` mode and ``Close`` runs in a ``finally``. An empty
    ``Read`` answer is the end of the file; reaching the cap first is reported as
    truncated instead of pretending the file ended.
    """
    node_id = str(object_id or "").strip()
    total, chunk = _caps(max_bytes, chunk_bytes)
    authorization = WriteAuthority(READ_AUTHORITY_SOURCE, node_id or "device file")
    try:
        methods = await resolve_file_methods(session, node_id)
        methods.require("Open", "Read", "Close")
    except FileTransferError as exc:
        return DeviceFileRead(
            node_id=node_id,
            outcome=FileOutcome.NOT_SENT,
            status="not sent",
            max_bytes=total,
            authority=authorization.describe(),
            notes=(str(exc),),
        )
    outcome = await _download(
        session,
        methods,
        max_bytes=total,
        chunk_bytes=chunk,
        authorization=authorization,
    )
    data = outcome.data
    return DeviceFileRead(
        node_id=node_id,
        outcome=outcome.outcome,
        status=outcome.status,
        data=data,
        chunks=outcome.chunks,
        truncated=outcome.truncated,
        max_bytes=total,
        sha256=hashlib.sha256(data).hexdigest() if data else "",
        authority=authorization.describe(),
        notes=tuple(outcome.notes),
    )


async def prepare_file_write(
    session: Any,
    object_id: str,
    text: str,
    *,
    chunk_bytes: int = DEFAULT_FILE_CHUNK_BYTES,
    read_back_bytes: int = MAX_FILE_READ_BACK_BYTES,
) -> DeviceFileWritePreview:
    """Read the object's methods once and validate one candidate write; sends nothing.

    The content is the operator's text as UTF-8. Empty content, content over the size
    cap and an object without ``Open``/``Write``/``Close`` all come back with a
    ``problem``, and nothing may be sent for such a preview.
    """
    node_id = str(object_id or "").strip()
    content = str(text or "")
    payload = content.encode("utf-8")
    size = len(payload)
    digest = hashlib.sha256(payload).hexdigest()
    total, chunk = _caps(MAX_FILE_TRANSFER_BYTES, chunk_bytes)
    back = max(0, min(MAX_FILE_READ_BACK_BYTES, int(read_back_bytes)))

    def refused(problem: str) -> DeviceFileWritePreview:
        return DeviceFileWritePreview(
            node_id=node_id,
            text=content,
            size=size,
            sha256=digest,
            chunk_bytes=chunk,
            max_bytes=total,
            read_back_bytes=0,
            problem=problem,
        )

    if not node_id:
        return refused("name the FileType object to write")
    if size == 0:
        return refused("nothing to write: the content is empty")
    if size > MAX_FILE_TRANSFER_BYTES:
        return refused(
            f"{size} bytes exceed the {MAX_FILE_TRANSFER_BYTES}-byte limit of one transfer; "
            "nothing is sent"
        )
    try:
        methods = await resolve_file_methods(session, node_id)
        methods.require("Open", "Write", "Close")
    except FileTransferError as exc:
        return refused(str(exc))
    warnings: list[str] = []
    if not methods.has("Read"):
        warnings.append(
            "the object exposes no Read method; the write cannot be read back and nothing is "
            "claimed about what the device kept"
        )
        back = 0
    else:
        back = min(back, size)
    if parse_node_id(node_id).NamespaceIndex == 0:
        warnings.append(
            "the object is in namespace 0 (the standard address space); a server may refuse the "
            "write"
        )
    return DeviceFileWritePreview(
        node_id=node_id,
        text=content,
        size=size,
        sha256=digest,
        chunk_bytes=chunk,
        max_bytes=total,
        read_back_bytes=back,
        methods=methods.names(),
        warnings=tuple(warnings),
    )


async def send_prepared_file_write(
    session: Any,
    preview: DeviceFileWritePreview,
    *,
    authorization: WriteAuthority,
) -> DeviceFileWriteResult:
    """Write one prepared file once and read a bounded prefix back.

    ``Open`` uses ``Write | EraseExisting`` so a shorter file cannot leave the tail of
    the previous one behind. Each chunk is one ``Write`` call; ``Close`` runs in a
    ``finally``. There is no retry, no resume and no undo: a refused or unanswered
    chunk leaves the file in a state this client reports as unknown.
    """
    described = authorization.describe()
    if not preview.can_send:
        raise ValueError(f"The file for {preview.node_id} cannot be sent: {preview.problem}")
    payload = preview.text.encode("utf-8")
    chunk = max(1, min(MAX_FILE_CHUNK_BYTES, int(preview.chunk_bytes or DEFAULT_FILE_CHUNK_BYTES)))
    methods = await resolve_file_methods(session, preview.node_id)
    methods.require("Open", "Write", "Close")

    chunks_sent = 0
    handle: int | None = None
    outcome: FileOutcome | None = None
    status = ""
    notes: list[str] = []
    total_chunks = max(1, (len(payload) + chunk - 1) // chunk)
    try:
        opened, problem = await _step(
            session, methods, "Open", [str(OPEN_MODE_WRITE)], authorization=authorization
        )
        if opened is None:
            outcome = FileOutcome.NOT_SENT
            status = "not sent"
            notes.append(problem)
        elif not opened.called:
            outcome = _outcome_of(opened)
            status = opened.status
            notes.append(f"Open returned {opened.status}; no data was sent")
        else:
            handle = _handle_of(opened)
            if handle is None:
                outcome = FileOutcome.OUTCOME_UNKNOWN
                status = opened.status
                notes.append(
                    "the device accepted Open but returned no usable file handle; nothing else "
                    "was sent and the file's state is unknown"
                )
            else:
                for index, offset in enumerate(range(0, len(payload), chunk), start=1):
                    piece = payload[offset : offset + chunk]
                    call, problem = await _step(
                        session,
                        methods,
                        "Write",
                        [str(handle), piece.hex()],
                        authorization=authorization,
                    )
                    if call is None:
                        outcome = FileOutcome.OUTCOME_UNKNOWN
                        status = "not sent"
                        notes.append(
                            f"Write of chunk {index} of {total_chunks} was not sent ({problem}); "
                            f"{chunks_sent} chunk(s) had been sent and the file's state is unknown"
                        )
                        break
                    if not call.called:
                        outcome = _outcome_of(call)
                        status = call.status
                        if outcome is FileOutcome.OUTCOME_UNKNOWN:
                            notes.append(
                                f"Write of chunk {index} of {total_chunks} got no answer; "
                                f"{chunks_sent} chunk(s) had been sent and the file may be partly "
                                "written"
                            )
                        else:
                            notes.append(
                                f"Write of chunk {index} of {total_chunks} returned "
                                f"{call.status}; {chunks_sent} chunk(s) had been sent and nothing "
                                "is rolled back, so the file's state is unknown"
                            )
                        break
                    chunks_sent += 1
    finally:
        if handle is not None:
            close_note = await _close_quietly(session, methods, handle, authorization)
            if close_note:
                notes.append(close_note)

    if outcome is not None:
        return DeviceFileWriteResult(
            node_id=preview.node_id,
            outcome=outcome,
            status=status or "no answer",
            size=len(payload),
            chunks=chunks_sent,
            authority=described,
            notes=tuple(notes),
        )

    read_back_bytes = 0
    matches: bool | None = None
    if not methods.has("Read"):
        notes.append(
            "the object exposes no Read method; the write was acknowledged and could not be "
            "read back"
        )
    elif preview.read_back_bytes <= 0:
        notes.append("no read-back was requested for this preview")
    else:
        wanted = min(len(payload), int(preview.read_back_bytes))
        back = await _download(
            session,
            methods,
            max_bytes=wanted,
            chunk_bytes=min(chunk, wanted),
            authorization=authorization,
        )
        if back.outcome is FileOutcome.DOWNLOADED:
            read_back_bytes = len(back.data)
            matches = back.data == payload[:wanted]
            if not matches:
                notes.append(
                    "the server accepted the write but the prefix read back differs from what "
                    "was sent; the read-back is evidence, not proof"
                )
        else:
            detail = "; ".join(back.notes) or back.status
            notes.append(
                f"the write was sent but the read-back did not complete ({detail}); nothing is "
                "claimed about what the device kept"
            )
    return DeviceFileWriteResult(
        node_id=preview.node_id,
        outcome=FileOutcome.UPLOADED,
        status="Good",
        size=len(payload),
        chunks=chunks_sent,
        read_back_bytes=read_back_bytes,
        read_back_matches=matches,
        authority=described,
        notes=tuple(notes),
    )


__all__ = [
    "FILE_METHOD_NAMES",
    "OPEN_MODE_READ",
    "OPEN_MODE_WRITE",
    "READ_AUTHORITY_SOURCE",
    "FileMethods",
    "prepare_file_write",
    "read_device_file",
    "resolve_file_methods",
    "send_prepared_file_write",
]
