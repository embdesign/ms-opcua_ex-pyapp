"""Device-file transfers against the demo server, through the one file path."""

from __future__ import annotations

from opcua_workbench.config import ConnectionSettings
from opcua_workbench.defaults import MAX_FILE_TRANSFER_BYTES
from opcua_workbench.demo.demo_server import DEMO_FILE_CONTENT
from opcua_workbench.models import FileOutcome, WriteAuthority

AUTHORITY = WriteAuthority("test:integration", "device file")
OBJECT = "ns=2;s=DeviceFile"


async def test_reading_the_demo_device_file_returns_its_content(service, demo_model) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    result = await service.read_device_file(OBJECT)
    assert result.outcome is FileOutcome.DOWNLOADED, result.describe()
    assert result.data == DEMO_FILE_CONTENT
    assert result.text() == DEMO_FILE_CONTENT.decode("utf-8")
    assert not result.truncated
    assert result.chunks >= 1
    assert result.sha256
    assert OBJECT in result.describe()
    assert demo_model.device_file.open_count == 1, "one read opens the file exactly once"


async def test_a_bounded_read_stops_at_the_cap_and_says_so(service, demo_model) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    result = await service.read_device_file(OBJECT, max_bytes=10, chunk_bytes=4)
    assert result.outcome is FileOutcome.DOWNLOADED, result.describe()
    assert result.data == DEMO_FILE_CONTENT[:10]
    assert result.truncated
    assert result.outcome.text == "read from the device"
    assert "may be longer" in result.describe()


async def test_a_write_replaces_the_file_and_reads_a_prefix_back(
    service, demo_model
) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    new_content = "device=demo\nline=Line2\n"
    preview = await service.file_write_preview(OBJECT, new_content)
    assert preview.can_send, preview.problem
    assert preview.methods == ("Open", "Read", "Write", "Close")
    result = await service.write_device_file(preview, authorization=AUTHORITY)
    assert result.outcome is FileOutcome.UPLOADED, result.describe()
    assert result.wrote
    assert result.read_back_matches is True
    assert result.read_back_bytes == len(new_content.encode("utf-8"))
    assert demo_model.device_file.data == new_content.encode("utf-8")

    read = await service.read_device_file(OBJECT)
    assert read.data == new_content.encode("utf-8")
    assert read.text() == new_content


async def test_a_shorter_write_does_not_leave_the_old_tail_behind(
    service, demo_model
) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    preview = await service.file_write_preview(OBJECT, "short\n")
    assert preview.can_send, preview.problem
    result = await service.write_device_file(preview, authorization=AUTHORITY)
    assert result.outcome is FileOutcome.UPLOADED, result.describe()
    read = await service.read_device_file(OBJECT)
    assert read.data == b"short\n"


async def test_a_write_larger_than_one_chunk_is_sent_in_several_calls(
    service, demo_model
) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    text = "0123456789" * 10
    preview = await service.file_write_preview(OBJECT, text, chunk_bytes=16)
    assert preview.can_send, preview.problem
    result = await service.write_device_file(preview, authorization=AUTHORITY)
    assert result.outcome is FileOutcome.UPLOADED, result.describe()
    assert result.chunks == 7
    assert result.read_back_matches is True
    assert demo_model.device_file.data == text.encode("utf-8")


async def test_an_object_without_file_methods_is_refused_before_anything_is_sent(
    service, demo_model
) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    read = await service.read_device_file("ns=2;s=Line1")
    assert read.outcome is FileOutcome.NOT_SENT
    assert "exposes no FileType method" in read.describe()
    preview = await service.file_write_preview("ns=2;s=Line1", "x")
    assert not preview.can_send
    assert "exposes no FileType method" in preview.problem


async def test_an_oversized_or_empty_write_is_refused_before_sending(
    service, demo_model
) -> None:
    await service.connect(ConnectionSettings(endpoint_url=demo_model.endpoint))
    empty = await service.file_write_preview(OBJECT, "")
    assert "content is empty" in empty.problem
    oversized = await service.file_write_preview(OBJECT, "x" * (MAX_FILE_TRANSFER_BYTES + 1))
    assert "exceed the" in oversized.problem
    assert demo_model.device_file.data == DEMO_FILE_CONTENT
