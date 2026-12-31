"""The one write path: typing, preview, one send, read-back evidence."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from asyncua import ua

from opcua_workbench.models import WriteAuthority, WriteOutcome
from opcua_workbench.opcua.write_service import (
    parse_value,
    prepare_restore,
    prepare_write,
    restorable_text,
    send_prepared_write,
    value_text,
)


class FakeSession:
    """A session that answers reads from a table and records every write."""

    def __init__(
        self,
        *,
        data_type: int = 11,
        value_rank: int = -1,
        current: object = 1.5,
        write_status: int = ua.StatusCodes.Good,
        fail_write: Exception | None = None,
        fail_read_back: bool = False,
    ) -> None:
        self.data_type = data_type
        self.value_rank = value_rank
        self.current = current
        self.write_status = write_status
        self.fail_write = fail_write
        self.fail_read_back = fail_read_back
        self.writes: list[ua.WriteParameters] = []
        self.write_calls = 0
        self.read_back_value = current
        # A fixed read-back, for a server that accepts a write and stores something else.
        self.read_back_override: object | None = None

    async def read(self, params: ua.ReadParameters) -> list[ua.DataValue]:
        if self.fail_read_back and len(params.NodesToRead) == 1:
            raise RuntimeError("the server dropped the read-back")
        out: list[ua.DataValue] = []
        for item in params.NodesToRead:
            dv = ua.DataValue()
            if item.AttributeId == ua.AttributeIds.DataType:
                dv.Value = ua.Variant(ua.NodeId(self.data_type, 0), ua.VariantType.NodeId)
            elif item.AttributeId == ua.AttributeIds.ValueRank:
                dv.Value = ua.Variant(self.value_rank, ua.VariantType.Int32)
            else:
                stored = (
                    self.read_back_value
                    if self.read_back_override is None
                    else self.read_back_override
                )
                try:
                    dv.Value = ua.Variant(stored, ua.VariantType(self.data_type))
                except ValueError:  # a DataType that is not a built-in type
                    dv.Value = ua.Variant(stored)
            out.append(dv)
        return out

    async def write(self, params: ua.WriteParameters) -> list[ua.StatusCode]:
        self.write_calls += 1
        if self.fail_write is not None:
            raise self.fail_write
        self.writes.append(params)
        # The value the node holds afterwards is what the write carried, unless the
        # test pinned a different read-back.
        if self.read_back_override is None:
            self.read_back_value = params.NodesToWrite[0].Value.Value.Value
        return [ua.StatusCode(self.write_status)]


def _authority() -> WriteAuthority:
    return WriteAuthority("test:unit", "the write path tests")


def test_a_scalar_value_is_typed_from_the_node_and_previewed() -> None:
    session = FakeSession(data_type=11, current=1.5)

    preview = asyncio.run(prepare_write(session, "ns=2;s=Temperature", "21.75"))

    assert preview.can_send
    assert preview.data_type_id == 11
    assert preview.data_type_name == "Double"
    assert preview.typed_name == "Double"
    assert preview.value_rank == -1
    assert preview.is_array is False
    assert "21.75" in preview.describe()
    assert session.write_calls == 0, "a preview never sends"


def test_an_unparsable_value_is_refused_before_anything_is_sent() -> None:
    session = FakeSession(data_type=1, current=True)

    preview = asyncio.run(prepare_write(session, "ns=2;s=Flag", "maybe"))

    assert preview.can_send is False
    assert "true or false" in preview.problem
    with pytest.raises(ValueError) as excinfo:
        asyncio.run(send_prepared_write(session, preview, authorization=_authority()))
    assert "cannot be sent" in str(excinfo.value)
    assert session.write_calls == 0


def test_an_out_of_range_integer_names_its_bounds() -> None:
    session = FakeSession(data_type=3, current=1)
    preview = asyncio.run(prepare_write(session, "ns=2;s=Byte", "300"))
    assert preview.can_send is False
    assert "between 0 and 255" in preview.problem


def test_a_non_builtin_data_type_is_refused_by_name_instead_of_guessed() -> None:
    session = FakeSession(data_type=1234, current=0)
    preview = asyncio.run(prepare_write(session, "ns=2;s=Enum", "1"))
    assert preview.can_send is False
    assert "built-in data types only" in preview.problem
    assert "i=1234" in preview.problem


def test_an_array_node_needs_json_and_is_sent_as_an_array() -> None:
    session = FakeSession(data_type=6, value_rank=0, current=[1, 2])
    refused = asyncio.run(prepare_write(session, "ns=2;s=Samples", "1,2,3"))
    assert refused.can_send is False
    assert "JSON list" in refused.problem

    preview = asyncio.run(prepare_write(session, "ns=2;s=Samples", "[7, 8]"))
    assert preview.can_send
    assert preview.is_array is True
    assert preview.typed_name == "Int32[]"

    result = asyncio.run(send_prepared_write(session, preview, authorization=_authority()))
    assert result.wrote is True
    written = session.writes[0].NodesToWrite[0]
    assert written.Value.Value.Value == [7, 8]
    assert written.Value.Value.is_array is True
    assert result.read_back_text == "[7, 8]"


@pytest.mark.parametrize(
    ("text", "data_type", "expected"),
    [
        ("true", 1, True),
        ("-12", 2, -12),
        ("65535", 5, 65535),
        ("2.5", 10, 2.5),
        ("plain text", 12, "plain text"),
        ("0a1b", 15, b"\x0a\x1b"),
    ],
)
def test_the_builtin_parsers(text, data_type, expected) -> None:
    assert parse_value(text, data_type, -1) == expected


def test_a_datetime_carries_a_timezone_and_a_guid_is_parsed() -> None:
    moment = parse_value("2026-12-14T10:00:00Z", 13, -1)
    assert moment == datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    assert str(parse_value("00000000-0000-0000-0000-000000000000", 14, -1)).startswith("0000")
    with pytest.raises(ValueError):
        parse_value("yesterday", 13, -1)
    with pytest.raises(ValueError):
        parse_value("not-a-guid", 14, -1)
    with pytest.raises(ValueError):
        parse_value("zz", 15, -1)


def test_one_send_reaches_the_server_once_with_the_value_attribute() -> None:
    session = FakeSession(data_type=6, current=1)
    preview = asyncio.run(prepare_write(session, "ns=2;s=Counter", "42"))

    result = asyncio.run(send_prepared_write(session, preview, authorization=_authority()))

    assert session.write_calls == 1, "a write is never retried"
    assert len(session.writes) == 1
    written = session.writes[0].NodesToWrite[0]
    assert written.AttributeId == ua.AttributeIds.Value
    assert written.Value.Value.VariantType == ua.VariantType.Int32
    assert result.outcome is WriteOutcome.WRITTEN
    assert result.status == "Good"
    assert result.matches is True
    assert result.read_back_text == "42"
    assert "sent 42" in result.describe()


def test_a_bad_status_is_a_refusal_and_is_not_read_back() -> None:
    session = FakeSession(data_type=6, write_status=ua.StatusCodes.BadUserAccessDenied)
    preview = asyncio.run(prepare_write(session, "ns=2;s=Counter", "42"))

    result = asyncio.run(send_prepared_write(session, preview, authorization=_authority()))

    assert result.outcome is WriteOutcome.REFUSED
    assert result.status == "BadUserAccessDenied"
    assert result.read_back_text is None
    assert result.wrote is False


def test_a_timeout_is_outcome_unknown_never_failed() -> None:
    session = FakeSession(fail_write=TimeoutError())
    preview = asyncio.run(prepare_write(session, "ns=2;s=Temperature", "3.5"))

    result = asyncio.run(send_prepared_write(session, preview, authorization=_authority()))

    assert result.outcome is WriteOutcome.OUTCOME_UNKNOWN
    assert result.status == "timeout"
    assert "read the node again" in result.describe()


def test_a_cancelled_send_propagates_so_the_caller_can_call_it_unknown() -> None:
    session = FakeSession(fail_write=asyncio.CancelledError())
    preview = asyncio.run(prepare_write(session, "ns=2;s=Temperature", "3.5"))

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(send_prepared_write(session, preview, authorization=_authority()))


def test_a_read_back_that_differs_is_reported_and_never_turned_into_a_claim() -> None:
    session = FakeSession(data_type=6)
    preview = asyncio.run(prepare_write(session, "ns=2;s=Counter", "42"))
    session.read_back_override = 41  # the server stored something else

    result = asyncio.run(send_prepared_write(session, preview, authorization=_authority()))

    assert result.outcome is WriteOutcome.WRITTEN
    assert result.matches is False
    assert result.read_back_text == "41"
    assert "evidence, not proof" in result.describe()


def test_a_failed_read_back_is_reported_as_unconfirmed_not_as_success() -> None:
    session = FakeSession(data_type=6, fail_read_back=True)
    preview = asyncio.run(prepare_write(session, "ns=2;s=Counter", "42"))

    result = asyncio.run(send_prepared_write(session, preview, authorization=_authority()))

    assert result.outcome is WriteOutcome.WRITTEN
    assert result.read_back_text is None
    assert result.matches is None
    assert "not shown as confirmed" in result.describe()


def test_an_authority_is_required_by_keyword_and_may_not_be_empty() -> None:
    session = FakeSession(data_type=6)
    preview = asyncio.run(prepare_write(session, "ns=2;s=Counter", "1"))

    with pytest.raises(TypeError):
        asyncio.run(send_prepared_write(session, preview, _authority()))  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        WriteAuthority("   ")
    assert session.write_calls == 0


def test_value_text_shows_the_payload_and_bounds_it() -> None:
    dv = ua.DataValue(ua.Variant(21.5, ua.VariantType.Double))
    assert value_text(dv) == "21.5"
    assert value_text(None) == ""
    long_text = ua.DataValue(ua.Variant("x" * 400, ua.VariantType.String))
    assert len(value_text(long_text)) == 200
    assert value_text(long_text).endswith("…")


def _value(payload: object, variant_type: ua.VariantType, *, is_array: bool = False) -> ua.DataValue:
    return ua.DataValue(ua.Variant(payload, variant_type, is_array=is_array))


@pytest.mark.parametrize(
    ("payload", "data_type", "variant", "expected"),
    [
        (True, 1, ua.VariantType.Boolean, "true"),
        (-12, 2, ua.VariantType.SByte, "-12"),
        (2.5, 10, ua.VariantType.Float, "2.5"),
        ("plain text", 12, ua.VariantType.String, "plain text"),
    ],
)
def test_a_previous_scalar_round_trips_through_the_one_parser(
    payload, data_type, variant, expected
) -> None:
    text = restorable_text(_value(payload, variant), data_type, -1)
    assert text == expected
    assert parse_value(text, data_type, -1) == payload


def test_datetime_guid_and_bytestring_previous_values_are_restorable() -> None:
    moment = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    assert parse_value(restorable_text(_value(moment, ua.VariantType.DateTime), 13, -1), 13, -1) == moment
    guid = uuid.UUID("00000000-0000-0000-0000-000000000001")
    assert restorable_text(_value(guid, ua.VariantType.Guid), 14, -1) == str(guid)
    assert restorable_text(_value(b"\x0a\x1b", ua.VariantType.ByteString), 15, -1) == "0a1b"


def test_an_array_previous_value_is_a_json_list_the_array_parse_accepts() -> None:
    strings = _value(["a", "b"], ua.VariantType.String, is_array=True)
    text = restorable_text(strings, 12, 0)
    assert text == '["a", "b"]'
    assert parse_value(text, 12, 0) == ["a", "b"]
    numbers = _value([1, 2, 3], ua.VariantType.Int32, is_array=True)
    assert restorable_text(numbers, 6, 1) == "[1, 2, 3]"


def test_a_value_this_build_cannot_type_is_not_offered_for_restore() -> None:
    assert restorable_text(None, 11, -1) == ""
    builtin = _value(1.5, ua.VariantType.Double)
    assert restorable_text(builtin, 1234, -1) == ""
    assert restorable_text(_value("not a number", ua.VariantType.String), 11, -1) == ""
    mismatched = _value([1.0], ua.VariantType.Double, is_array=True)
    assert restorable_text(mismatched, 11, -1) == ""


def test_a_preview_records_the_restorable_text_of_the_value_it_read() -> None:
    session = FakeSession(data_type=11, current=10.0)
    preview = asyncio.run(prepare_write(session, "ns=2;s=Setpoint", "12.5"))
    assert preview.current_text == "10.0"
    assert preview.restorable_text == "10.0"
    unknown = FakeSession(data_type=1234, current=0)
    refused = asyncio.run(prepare_write(unknown, "ns=2;s=Enum", "1"))
    assert refused.restorable_text == ""


def test_an_explicit_restore_is_the_same_typed_write_of_the_previous_value() -> None:
    session = FakeSession(data_type=11, current=12.5)
    preview = asyncio.run(
        prepare_restore(
            session, "ns=2;s=Setpoint", "10.0", previous_source="2026-12-31T10:00:00Z"
        )
    )
    assert preview.can_send
    assert preview.previous_text == "10.0"
    assert preview.previous_source == "2026-12-31T10:00:00Z"
    assert preview.write.typed_name == "Double"
    assert preview.write.current_text == "12.5"
    assert "Restore ns=2;s=Setpoint to '10.0'" in preview.describe()
    assert "read 2026-12-31T10:00:00Z" in preview.describe()
    assert session.write_calls == 0, "a restore preview never sends"

    result = asyncio.run(
        send_prepared_write(session, preview.write, authorization=_authority())
    )
    assert session.write_calls == 1, "a restore is one more write, never retried"
    assert result.wrote is True
    assert result.read_back_text == "10.0"


def test_a_previous_value_that_no_longer_types_is_refused_before_anything_is_sent() -> None:
    session = FakeSession(data_type=11, current=12.5)
    preview = asyncio.run(prepare_restore(session, "ns=2;s=Setpoint", "not a number"))
    assert preview.can_send is False
    assert "needs a number" in preview.problem
    assert preview.problem in preview.describe()
    with pytest.raises(ValueError):
        asyncio.run(send_prepared_write(session, preview.write, authorization=_authority()))
    assert session.write_calls == 0
