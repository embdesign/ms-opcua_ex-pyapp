"""Event configuration and record facts."""

from __future__ import annotations

from datetime import UTC, datetime

from asyncua import ua
from asyncua.common.events import Event

from opcua_workbench import defaults
from opcua_workbench.models import EventConfig, EventRecord
from opcua_workbench.opcua.event_session import record_from_event


def test_config_is_clamped_to_the_declared_bounds() -> None:
    config = EventConfig(
        publishing_interval_ms=1,
        queue_size=10_000,
        keep_rows=1,
    ).normalised()
    assert config.publishing_interval_ms == defaults.MIN_PUBLISHING_INTERVAL_MS
    assert config.queue_size == defaults.MAX_EVENT_QUEUE_SIZE
    assert config.keep_rows == defaults.MIN_EVENT_KEEP_ROWS


def test_describe_names_every_effective_setting() -> None:
    text = EventConfig(publishing_interval_ms=250, queue_size=5).normalised().describe()
    assert "publishing 250 ms" in text
    assert "queue 5" in text
    assert f"keep {defaults.DEFAULT_EVENT_KEEP_ROWS} row(s)" in text


def test_an_unstated_severity_is_named_not_zero() -> None:
    record = EventRecord(
        event_type="BaseEventType",
        source_name="Server",
        source_node="i=2253",
        message="nothing happened",
    )
    assert record.severity_text() == "not stated"
    assert record.line() == "[not stated] BaseEventType from Server: nothing happened"


def test_an_unknown_source_is_named() -> None:
    record = EventRecord(event_type="BaseEventType", source_name="", source_node="", message="m")
    assert record.source_text() == "unknown source"


def test_a_record_keeps_the_fields_the_server_filled_in() -> None:
    event = Event.from_field_dict(
        {
            "EventType": ua.Variant(ua.NodeId(2041), ua.VariantType.NodeId),
            "SourceName": ua.Variant("Line1", ua.VariantType.String),
            "SourceNode": ua.Variant(ua.NodeId(85), ua.VariantType.NodeId),
            "Message": ua.Variant(ua.LocalizedText("Demo event 1"), ua.VariantType.LocalizedText),
            "Severity": ua.Variant(300, ua.VariantType.UInt16),
            "Time": ua.Variant(datetime(2026, 12, 12, 9, 0, tzinfo=UTC), ua.VariantType.DateTime),
            "EventId": ua.Variant(b"\x01\x02", ua.VariantType.ByteString),
            "AckedState/Id": ua.Variant(True, ua.VariantType.Boolean),
        }
    )

    record = record_from_event(event)

    assert record.event_type == "i=2041"
    assert record.source_name == "Line1"
    assert record.source_node == "i=85"
    assert record.message == "Demo event 1"
    assert record.severity == 300
    assert record.event_time == datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
    fields = dict(record.fields)
    assert fields["EventId"] == "0102"
    assert fields["AckedState/Id"] == "True"


def test_an_event_without_a_time_says_so_instead_of_inventing_one() -> None:
    event = Event.from_field_dict({"Message": ua.Variant("m", ua.VariantType.String)})

    record = record_from_event(event)

    assert record.event_time is None
    assert record.severity is None
    assert record.event_type == "not stated"
    assert ("Message", "m") in record.fields
