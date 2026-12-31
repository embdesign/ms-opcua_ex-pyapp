"""The one device-file path: bounded transfer, one send per call, honest outcomes."""

from __future__ import annotations

from typing import Any

import pytest
from asyncua import ua

from opcua_workbench.defaults import MAX_FILE_TRANSFER_BYTES
from opcua_workbench.models import (
    DeviceFileRead,
    DeviceFileWritePreview,
    DeviceFileWriteResult,
    FileOutcome,
    WriteAuthority,
)
from opcua_workbench.opcua import file_transfer
from opcua_workbench.opcua.file_transfer import (
    OPEN_MODE_READ,
    OPEN_MODE_WRITE,
    prepare_file_write,
    read_device_file,
    resolve_file_methods,
    send_prepared_file_write,
)

AUTHORITY = WriteAuthority("test:unit", "device file")
OBJECT = "ns=2;s=DeviceFile"

_SPEC_TYPES: dict[str, tuple[Any, ...]] = {
    "Open": (ua.ObjectIds.Byte,),
    "Read": (ua.ObjectIds.UInt32, ua.ObjectIds.Int32),
    "Write": (ua.ObjectIds.UInt32, ua.ObjectIds.ByteString),
    "Close": (ua.ObjectIds.UInt32,),
}


class FakeArgument:
    """A duck-typed ``Argument`` (asyncua ships two classes; see api-verification)."""

    def __init__(self, data_type: int) -> None:
        self.Name = ""
        self.DataType = ua.NodeId(data_type, 0)
        self.ValueRank = -1


class FakeFileSession:
    """A session with one FileType-shaped object, answering Browse/Read/Call.

    ``fail_method`` answers a per-call refusal, ``timeout_method`` raises
    ``TimeoutError``, ``bad_handle`` makes ``Open`` answer no usable handle and
    ``wrong_read_type`` makes ``Read`` answer a String instead of a ByteString.
    """

    def __init__(
        self,
        content: bytes = b"device=demo\n",
        *,
        methods: tuple[str, ...] = ("Open", "Read", "Write", "Close"),
        fail_method: str = "",
        fail_status: int = ua.StatusCodes.BadUserAccessDenied,
        timeout_method: str = "",
        bad_handle: bool = False,
        wrong_read_type: bool = False,
    ) -> None:
        self.data = bytes(content)
        self.position = 0
        self.methods = methods
        self.fail_method = fail_method
        self.fail_status = fail_status
        self.timeout_method = timeout_method
        self.bad_handle = bad_handle
        self.wrong_read_type = wrong_read_type
        self.calls: list[str] = []
        self.open_modes: list[int] = []
        self.handle = 0

    # -- browse/read ------------------------------------------------------
    def _name_of(self, node_id: str) -> str:
        return node_id.rsplit("=", 1)[-1]

    async def browse(self, params: ua.BrowseParameters) -> list[ua.BrowseResult]:
        result = ua.BrowseResult()
        result.StatusCode = ua.StatusCode(ua.StatusCodes.Good)
        node_id = params.NodesToBrowse[0].NodeId.to_string()
        if node_id == OBJECT:
            for name in self.methods:
                reference = ua.ReferenceDescription()
                reference.NodeId = ua.NodeId.from_string(f"ns=2;s={name}")
                reference.BrowseName = ua.QualifiedName(name, 2)
                reference.DisplayName = ua.LocalizedText(name)
                reference.NodeClass = ua.NodeClass.Method
                reference.ReferenceTypeId = ua.NodeId(ua.ObjectIds.HasComponent)
                reference.IsForward = True
                result.References.append(reference)
        else:
            name = self._name_of(node_id)
            if name in _SPEC_TYPES:
                reference = ua.ReferenceDescription()
                reference.NodeId = ua.NodeId.from_string(f"ns=2;s={name}/InputArguments")
                reference.BrowseName = ua.QualifiedName("InputArguments", 0)
                reference.DisplayName = ua.LocalizedText("InputArguments")
                reference.NodeClass = ua.NodeClass.Variable
                reference.ReferenceTypeId = ua.NodeId(ua.ObjectIds.HasProperty)
                reference.IsForward = True
                result.References.append(reference)
        return [result]

    async def read(self, params: ua.ReadParameters) -> list[ua.DataValue]:
        out: list[ua.DataValue] = []
        for item in params.NodesToRead:
            node_id = item.NodeId.to_string()
            name = self._name_of(node_id).replace("/InputArguments", "")
            value = ua.DataValue()
            specs = [FakeArgument(identifier) for identifier in _SPEC_TYPES.get(name, ())]
            value.Value = ua.Variant(specs, ua.VariantType.ExtensionObject)
            out.append(value)
        return out

    # -- the Call service --------------------------------------------------
    async def call(self, requests: list[ua.CallMethodRequest]) -> list[ua.CallMethodResult]:
        request = requests[0]
        name = self._name_of(request.MethodId.to_string())
        self.calls.append(name)
        if name == self.timeout_method:
            raise TimeoutError("the device did not answer")
        result = ua.CallMethodResult()
        if name == self.fail_method:
            result.StatusCode = ua.StatusCode(self.fail_status)
            return [result]
        result.StatusCode = ua.StatusCode(ua.StatusCodes.Good)
        arguments = [argument.Value for argument in request.InputArguments]
        if name == "Open":
            self.open_modes.append(int(arguments[0]))
            if int(arguments[0]) & int(ua.OpenFileMode.Write.value):
                self.data = b""
            self.handle += 1
            if not self.bad_handle:
                result.OutputArguments = [ua.Variant(self.handle, ua.VariantType.UInt32)]
            self.position = 0
        elif name == "Read":
            wanted = max(0, int(arguments[1]))
            chunk = self.data[self.position : self.position + wanted]
            self.position += len(chunk)
            if self.wrong_read_type:
                result.OutputArguments = [ua.Variant("not bytes", ua.VariantType.String)]
            else:
                result.OutputArguments = [ua.Variant(chunk, ua.VariantType.ByteString)]
        elif name == "Write":
            self.data += bytes(arguments[1])
            self.position = len(self.data)
        return [result]


# -- method resolution ------------------------------------------------------


async def test_the_methods_come_from_the_objects_own_children() -> None:
    methods = await resolve_file_methods(FakeFileSession(), OBJECT)
    assert methods.names() == ("Open", "Read", "Write", "Close")
    assert methods.methods["Read"] == "ns=2;s=Read"
    assert methods.missing == ()

    partial = await resolve_file_methods(FakeFileSession(methods=("Open", "Close")), OBJECT)
    assert partial.missing == ("Read", "Write")
    with pytest.raises(file_transfer.FileTransferError) as refused:
        partial.require("Open", "Write", "Close")
    assert "Write" in str(refused.value)
    assert "nothing was sent" in str(refused.value)


async def test_an_unaddressable_object_is_named_rather_than_browsed() -> None:
    with pytest.raises(file_transfer.FileTransferError) as refused:
        await resolve_file_methods(FakeFileSession(), "not a node id")
    assert "node" in str(refused.value).lower()


def test_the_open_modes_are_the_installed_enums_values() -> None:
    assert OPEN_MODE_READ == 1
    assert OPEN_MODE_WRITE == 2 | 4


# -- read -------------------------------------------------------------------


async def test_a_read_opens_reads_and_closes_once_within_its_chunk_size() -> None:
    session = FakeFileSession(content=b"abcdefghij")
    result = await read_device_file(session, OBJECT, max_bytes=16, chunk_bytes=4)
    assert result.outcome is FileOutcome.DOWNLOADED, result.describe()
    assert result.data == b"abcdefghij"
    assert result.chunks == 3
    assert not result.truncated
    assert result.size == 10
    assert result.sha256
    assert session.open_modes == [OPEN_MODE_READ]
    assert session.calls == ["Open", "Read", "Read", "Read", "Read", "Close"]
    assert "read from the device" in result.describe()


async def test_a_read_that_reaches_the_cap_says_it_stopped_there() -> None:
    session = FakeFileSession(content=b"abcdefghij")
    result = await read_device_file(session, OBJECT, max_bytes=5, chunk_bytes=4)
    assert result.outcome is FileOutcome.DOWNLOADED
    assert result.data == b"abcde"
    assert result.truncated
    assert "5-byte cap" in result.describe()
    assert "may be longer" in result.describe()
    assert session.calls.count("Close") == 1


async def test_a_read_on_an_object_without_file_methods_sends_nothing() -> None:
    session = FakeFileSession(methods=("Open",))
    result = await read_device_file(session, "ns=2;s=Line1")
    assert result.outcome is FileOutcome.NOT_SENT
    assert "exposes no FileType method" in result.describe()
    assert session.calls == []


async def test_a_refused_read_and_a_timed_out_read_are_reported_honestly() -> None:
    refused = await read_device_file(FakeFileSession(fail_method="Open"), OBJECT)
    assert refused.outcome is FileOutcome.REFUSED
    assert refused.status == "BadUserAccessDenied"
    assert "refused by the device" in refused.describe()

    mid = await read_device_file(
        FakeFileSession(content=b"abcdefgh", fail_method="Read"), OBJECT, chunk_bytes=4
    )
    assert mid.outcome is FileOutcome.REFUSED
    assert "0 chunk(s) had arrived" in mid.describe()

    timeout = await read_device_file(FakeFileSession(timeout_method="Read"), OBJECT)
    assert timeout.outcome is FileOutcome.OUTCOME_UNKNOWN
    assert "outcome unknown" in timeout.describe()


async def test_a_read_that_answers_no_handle_or_the_wrong_type_is_incomplete() -> None:
    no_handle = await read_device_file(FakeFileSession(bad_handle=True), OBJECT)
    assert no_handle.outcome is FileOutcome.INCOMPLETE
    assert "no usable file handle" in no_handle.describe()

    wrong = await read_device_file(FakeFileSession(wrong_read_type=True), OBJECT)
    assert wrong.outcome is FileOutcome.INCOMPLETE
    assert "ByteString was expected" in wrong.describe()


# -- write preview ----------------------------------------------------------


async def test_a_preview_names_the_size_the_methods_and_the_read_back() -> None:
    preview = await prepare_file_write(FakeFileSession(), OBJECT, "hello\n")
    assert preview.can_send, preview.problem
    assert preview.size == 6
    assert preview.methods == ("Open", "Read", "Write", "Close")
    assert preview.read_back_bytes == 6
    assert preview.sha256
    assert "Write 6 byte(s)" in preview.describe()
    assert "read at most 6 byte(s) back" in preview.describe()


async def test_a_preview_refuses_empty_oversized_and_unusable_requests() -> None:
    empty = await prepare_file_write(FakeFileSession(), OBJECT, "")
    assert "content is empty" in empty.problem
    assert not empty.can_send

    huge = await prepare_file_write(
        FakeFileSession(), OBJECT, "x" * (MAX_FILE_TRANSFER_BYTES + 1)
    )
    assert "exceed the" in huge.problem

    no_object = await prepare_file_write(FakeFileSession(), "", "hello")
    assert "name the FileType object" in no_object.problem

    no_write = await prepare_file_write(
        FakeFileSession(methods=("Open", "Read", "Close")), OBJECT, "hello"
    )
    assert "exposes no FileType method Write" in no_write.problem

    unknown = await prepare_file_write(FakeFileSession(), "ns=2;s=Missing|bad", "hello")
    assert unknown.problem


async def test_a_preview_without_a_read_method_says_the_write_cannot_be_read_back() -> None:
    preview = await prepare_file_write(
        FakeFileSession(methods=("Open", "Write", "Close")), OBJECT, "hello"
    )
    assert preview.can_send
    assert preview.read_back_bytes == 0
    assert any("cannot be read back" in warning for warning in preview.warnings)


# -- write ------------------------------------------------------------------


async def test_a_write_opens_writes_in_chunks_closes_and_reads_a_prefix_back() -> None:
    session = FakeFileSession(content=b"old content that is longer\n")
    preview = await prepare_file_write(session, OBJECT, "hello device\n", chunk_bytes=5)
    assert preview.can_send, preview.problem
    result = await send_prepared_file_write(
        session, preview, authorization=WriteAuthority("operator-dialog", "test")
    )
    assert result.outcome is FileOutcome.UPLOADED, result.describe()
    assert result.wrote
    assert result.chunks == 3
    assert result.read_back_matches is True
    assert result.read_back_bytes == len(b"hello device\n")
    assert result.authority == "operator-dialog (test)"
    assert session.data == b"hello device\n"
    assert session.open_modes == [OPEN_MODE_WRITE, OPEN_MODE_READ]
    assert session.calls == [
        "Open",
        "Write",
        "Write",
        "Write",
        "Close",
        "Open",
        "Read",
        "Read",
        "Read",
        "Close",
    ]
    assert "written to the device" in result.describe()
    assert "read back and equal" in result.describe()


async def test_a_read_back_that_differs_is_reported_as_evidence_only() -> None:
    class LyingSession(FakeFileSession):
        async def call(self, requests):  # noqa: ANN001, ANN202 - fake session
            results = await super().call(requests)
            name = self.calls[-1]
            if name == "Write":
                self.data = b"something else entirely"
            return results

    session = LyingSession()
    preview = await prepare_file_write(session, OBJECT, "hello")
    result = await send_prepared_file_write(session, preview, authorization=AUTHORITY)
    assert result.outcome is FileOutcome.UPLOADED
    assert result.read_back_matches is False
    assert "differ from what was sent" in result.describe()
    assert "evidence, not proof" in result.describe()


async def test_a_refused_write_chunk_names_what_was_sent_and_says_the_state_is_unknown() -> None:
    session = FakeFileSession(fail_method="Write")
    preview = await prepare_file_write(session, OBJECT, "0123456789", chunk_bytes=4)
    result = await send_prepared_file_write(session, preview, authorization=AUTHORITY)
    assert result.outcome is FileOutcome.REFUSED
    assert result.status == "BadUserAccessDenied"
    assert "chunk 1 of 3" in result.describe()
    assert "nothing is rolled back" in result.describe()
    assert session.calls == ["Open", "Write", "Close"]


async def test_a_write_that_times_out_or_loses_its_handle_is_outcome_unknown() -> None:
    timeout = FakeFileSession(timeout_method="Write")
    preview = await prepare_file_write(timeout, OBJECT, "hello")
    result = await send_prepared_file_write(timeout, preview, authorization=AUTHORITY)
    assert result.outcome is FileOutcome.OUTCOME_UNKNOWN
    assert "may be partly written" in result.describe()

    no_handle = FakeFileSession(bad_handle=True)
    preview = await prepare_file_write(no_handle, OBJECT, "hello")
    result = await send_prepared_file_write(no_handle, preview, authorization=AUTHORITY)
    assert result.outcome is FileOutcome.OUTCOME_UNKNOWN
    assert "no usable file handle" in result.describe()
    assert no_handle.calls == ["Open"]


async def test_a_write_without_a_read_method_is_acknowledged_and_not_read_back() -> None:
    session = FakeFileSession(methods=("Open", "Write", "Close"))
    preview = await prepare_file_write(session, OBJECT, "hello")
    result = await send_prepared_file_write(session, preview, authorization=AUTHORITY)
    assert result.outcome is FileOutcome.UPLOADED
    assert result.read_back_matches is None
    assert "could not be read back" in result.describe()
    assert "Read" not in session.calls


async def test_a_write_with_a_problem_preview_is_never_sent() -> None:
    session = FakeFileSession()
    with pytest.raises(ValueError, match="cannot be sent"):
        await send_prepared_file_write(
            session,
            DeviceFileWritePreview(node_id=OBJECT, text="", size=0, problem="content is empty"),
            authorization=AUTHORITY,
        )
    assert session.calls == []


# -- models -----------------------------------------------------------------


def test_the_file_outcome_vocabulary_has_a_text_for_every_value() -> None:
    for outcome in FileOutcome:
        assert outcome.text
        assert DeviceFileRead(node_id=OBJECT, outcome=outcome, status="Good").describe()
        assert DeviceFileWriteResult(node_id=OBJECT, outcome=outcome, status="Good").describe()


def test_a_failed_read_describes_itself_without_claiming_content() -> None:
    read = DeviceFileRead(
        node_id=OBJECT,
        outcome=FileOutcome.NOT_SENT,
        status="not sent",
        notes=("no such method",),
    )
    text = read.describe()
    assert "not sent" in text
    assert "no such method" in text
    assert not text.endswith("..")


def test_a_write_preview_with_a_problem_describes_the_problem() -> None:
    preview = DeviceFileWritePreview(node_id=OBJECT, text="x", size=1, problem="too large")
    assert not preview.can_send
    assert "too large" in preview.describe()


def test_the_write_service_sends_one_call_request_per_step() -> None:
    """The file path never builds a call request of its own."""
    text = (
        __import__("pathlib").Path(file_transfer.__file__).read_text(encoding="utf-8")
    )
    assert "session.call(" not in text
    assert "CallMethodRequest" not in text
    assert "write_service.prepare_call" in text
    assert "write_service.send_prepared_call" in text
    assert "authorization: WriteAuthority" in text
    assert "authorization: WriteAuthority =" not in text
