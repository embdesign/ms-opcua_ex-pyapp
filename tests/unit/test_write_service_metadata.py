"""The metadata half of the one write path: preview, one send, read-back evidence."""

from __future__ import annotations

import pytest
from asyncua import ua

from opcua_workbench.models import WriteAuthority, WriteOutcome
from opcua_workbench.opcua.write_service import (
    metadata_text,
    prepare_metadata_write,
    send_prepared_metadata_write,
)

AUTHORITY = WriteAuthority("test:unit", "metadata write")
NODE = "ns=2;s=Line1"


class FakeMetadataSession:
    """A session holding the three metadata attributes of one node and recording writes."""

    def __init__(
        self,
        *,
        write_status: int = ua.StatusCodes.Good,
        fail_write: Exception | None = None,
        store_override: object | None = None,
        fail_read_after_write: bool = False,
    ) -> None:
        self.attributes: dict[ua.AttributeIds, ua.DataValue] = {
            ua.AttributeIds.Description: ua.DataValue(
                ua.Variant(ua.LocalizedText("old description"), ua.VariantType.LocalizedText)
            ),
            ua.AttributeIds.DisplayName: ua.DataValue(
                ua.Variant(ua.LocalizedText("Line1"), ua.VariantType.LocalizedText)
            ),
            ua.AttributeIds.BrowseName: ua.DataValue(
                ua.Variant(ua.QualifiedName("Line1", 0), ua.VariantType.QualifiedName)
            ),
        }
        self.write_status = write_status
        self.fail_write = fail_write
        self.store_override = store_override
        self.fail_read_after_write = fail_read_after_write
        self.writes: list[ua.WriteValue] = []
        self.write_calls = 0
        self.read_calls = 0

    async def read(self, params: ua.ReadParameters) -> list[ua.DataValue]:
        self.read_calls += 1
        if self.fail_read_after_write and self.write_calls:
            raise RuntimeError("the server dropped the read-back")
        out: list[ua.DataValue] = []
        for item in params.NodesToRead:
            if item.NodeId.to_string() != NODE:
                dv = ua.DataValue()
                dv.StatusCode = ua.StatusCode(ua.StatusCodes.BadNodeIdUnknown)
                out.append(dv)
                continue
            stored = self.attributes.get(item.AttributeId)
            if stored is None:
                dv = ua.DataValue()
                dv.StatusCode = ua.StatusCode(ua.StatusCodes.BadAttributeIdInvalid)
                out.append(dv)
            else:
                out.append(stored)
        return out

    async def write(self, params: ua.WriteParameters) -> list[ua.StatusCode]:
        self.write_calls += 1
        self.writes.extend(params.NodesToWrite)
        if self.fail_write is not None:
            raise self.fail_write
        if self.write_status != ua.StatusCodes.Good:
            return [ua.StatusCode(self.write_status)]
        for value in params.NodesToWrite:
            payload = (
                self.store_override
                if self.store_override is not None
                else value.Value.Value.Value
            )
            variant_type = (
                ua.VariantType.LocalizedText
                if isinstance(payload, ua.LocalizedText)
                else ua.VariantType.QualifiedName
            )
            self.attributes[value.AttributeId] = ua.DataValue(
                ua.Variant(payload, variant_type)
            )
        return [ua.StatusCode(ua.StatusCodes.Good)]


# -- preview ---------------------------------------------------------------


async def test_a_description_preview_shows_the_current_text_and_types_it() -> None:
    preview = await prepare_metadata_write(
        FakeMetadataSession(), NODE, "Description", "new description"
    )
    assert preview.can_send, preview.problem
    assert preview.attribute == "Description"
    assert preview.current_text == "old description"
    assert preview.new_text == "new description"
    assert preview.typed_name == "LocalizedText"
    assert "old description" in preview.describe()
    assert "new description" in preview.describe()


async def test_a_browse_name_preview_keeps_or_sets_its_namespace() -> None:
    plain = await prepare_metadata_write(FakeMetadataSession(), NODE, "browsename", "Renamed")
    assert plain.can_send, plain.problem
    assert plain.attribute == "BrowseName"
    assert plain.new_text == "Renamed"
    assert plain.current_text == "Line1"
    scoped = await prepare_metadata_write(
        FakeMetadataSession(), NODE, "BrowseName", "2:Renamed"
    )
    assert scoped.new_text == "2:Renamed"
    assert scoped.typed_name == "QualifiedName"
    empty = await prepare_metadata_write(FakeMetadataSession(), NODE, "BrowseName", "  ")
    assert "browse name must not be empty" in empty.problem


async def test_an_unknown_attribute_or_unreadable_node_is_refused_in_the_preview() -> None:
    unknown = await prepare_metadata_write(FakeMetadataSession(), NODE, "Value", "1")
    assert "Description, DisplayName or BrowseName" in unknown.problem
    missing = await prepare_metadata_write(
        FakeMetadataSession(), "ns=2;s=Missing", "Description", "x"
    )
    assert "could not be read" in missing.problem
    assert "BadNodeIdUnknown" in missing.problem


async def test_an_empty_description_is_previewed_with_a_warning() -> None:
    preview = await prepare_metadata_write(FakeMetadataSession(), NODE, "Description", "")
    assert preview.can_send
    assert preview.new_text == ""
    assert any("empty" in warning for warning in preview.warnings)


# -- send ------------------------------------------------------------------


async def test_sending_a_description_writes_once_and_reads_it_back() -> None:
    session = FakeMetadataSession()
    preview = await prepare_metadata_write(session, NODE, "Description", "new description")
    result = await send_prepared_metadata_write(session, preview, authorization=AUTHORITY)
    assert result.outcome is WriteOutcome.WRITTEN, result.describe()
    assert session.write_calls == 1
    written = session.writes[0]
    assert written.NodeId.to_string() == NODE
    assert written.AttributeId == ua.AttributeIds.Description
    assert isinstance(written.Value.Value.Value, ua.LocalizedText)
    assert written.Value.Value.Value.Text == "new description"
    assert result.read_back_text == "new description"
    assert result.matches is True
    assert result.authority == "test:unit (metadata write)"


async def test_sending_a_browse_name_writes_a_qualified_name() -> None:
    session = FakeMetadataSession()
    preview = await prepare_metadata_write(session, NODE, "BrowseName", "2:Renamed")
    result = await send_prepared_metadata_write(session, preview, authorization=AUTHORITY)
    assert result.outcome is WriteOutcome.WRITTEN, result.describe()
    written = session.writes[0]
    assert written.AttributeId == ua.AttributeIds.BrowseName
    payload = written.Value.Value.Value
    assert isinstance(payload, ua.QualifiedName)
    assert payload.NamespaceIndex == 2 and payload.Name == "Renamed"
    assert result.read_back_text == "2:Renamed"
    assert result.matches is True


async def test_a_metadata_timeout_or_refusal_is_reported_honestly() -> None:
    timeout = await send_prepared_metadata_write(
        FakeMetadataSession(fail_write=TimeoutError()),
        await prepare_metadata_write(FakeMetadataSession(), NODE, "Description", "x"),
        authorization=AUTHORITY,
    )
    assert timeout.outcome is WriteOutcome.OUTCOME_UNKNOWN
    assert "before repeating" in timeout.describe()
    refused = await send_prepared_metadata_write(
        FakeMetadataSession(write_status=ua.StatusCodes.BadUserAccessDenied),
        await prepare_metadata_write(FakeMetadataSession(), NODE, "Description", "x"),
        authorization=AUTHORITY,
    )
    assert refused.outcome is WriteOutcome.REFUSED
    assert refused.status == "BadUserAccessDenied"


async def test_a_different_or_unreadable_read_back_is_evidence_not_proof() -> None:
    different = await send_prepared_metadata_write(
        FakeMetadataSession(store_override=ua.LocalizedText("something else")),
        await prepare_metadata_write(FakeMetadataSession(), NODE, "Description", "x"),
        authorization=AUTHORITY,
    )
    assert different.outcome is WriteOutcome.WRITTEN
    assert different.matches is False
    assert "evidence, not proof" in different.describe()
    unreadable = await send_prepared_metadata_write(
        FakeMetadataSession(fail_read_after_write=True),
        await prepare_metadata_write(FakeMetadataSession(), NODE, "Description", "x"),
        authorization=AUTHORITY,
    )
    assert unreadable.outcome is WriteOutcome.WRITTEN
    assert unreadable.read_back_text is None
    assert "not shown as confirmed" in unreadable.describe()


async def test_an_unsendable_preview_raises_without_a_write() -> None:
    session = FakeMetadataSession()
    preview = await prepare_metadata_write(session, NODE, "Value", "1")
    with pytest.raises(ValueError, match="cannot be sent"):
        await send_prepared_metadata_write(session, preview, authorization=AUTHORITY)
    assert session.write_calls == 0


def test_metadata_text_reads_localized_text_and_qualified_names() -> None:
    localized = ua.DataValue(
        ua.Variant(ua.LocalizedText("hello"), ua.VariantType.LocalizedText)
    )
    qualified = ua.DataValue(
        ua.Variant(ua.QualifiedName("Line1", 2), ua.VariantType.QualifiedName)
    )
    assert metadata_text(localized) == "hello"
    assert metadata_text(qualified) == "2:Line1"
    assert metadata_text(None) == ""
