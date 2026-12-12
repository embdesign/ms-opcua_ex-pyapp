"""Domain value types and their honesty rules."""

from __future__ import annotations

import pytest

from opcua_workbench.errors import InvalidNodeIdError
from opcua_workbench.models import (
    BrowseOptions,
    ChildEntry,
    LayoutDocument,
    NodeAttribute,
    NodeDetails,
    clean_node_id,
)
from opcua_workbench.opcua.ua_names import node_class_name, status_name, value_rank_label


@pytest.mark.parametrize("text", ["i=85", "ns=2;i=42", "ns=1;s=Temperature", "ns=3;g=1a2b", "ns=1;b=AAAA"])
def test_accepted_node_ids(text: str) -> None:
    assert clean_node_id(text) == text


@pytest.mark.parametrize("text", ["", "85", "ns=2", "nsu=http://x;i=1", "ns=2;x=1", "abc"])
def test_refused_node_ids_name_the_expected_forms(text: str) -> None:
    with pytest.raises(InvalidNodeIdError, match="Expected forms"):
        clean_node_id(text)


def test_browse_options_describe_every_effective_setting() -> None:
    options = BrowseOptions(include_subtypes=False, max_references_per_node=50)
    text = options.describe()
    assert "i=33" in text
    assert "Forward" in text
    assert "up to 50" in text
    assert "subtypes" not in text


def test_value_rank_zero_is_not_scalar() -> None:
    assert value_rank_label(-1).startswith("-1 (scalar")
    assert value_rank_label(0).startswith("0 (one or more dimensions")
    assert value_rank_label(1).startswith("1 (one dimension")


def test_node_class_and_status_names_never_raise() -> None:
    assert node_class_name(2) == "Variable"
    assert node_class_name(None) == "Unspecified"
    assert status_name(None) == "BadNoResult"


def test_unavailable_attribute_is_marked_not_empty() -> None:
    attribute = NodeAttribute("Value", "", status="BadAttributeIdInvalid")
    assert not attribute.available
    assert attribute.status == "BadAttributeIdInvalid"


def test_node_details_attribute_rows_keep_a_stable_order() -> None:
    details = NodeDetails(
        node_id="ns=2;s=Temperature",
        browse_name="2:Temperature",
        display_name="Temperature",
        node_class="Variable",
        data_type="i=11",
        value_rank="-1 (scalar)",
        attributes=[NodeAttribute("AccessLevel", "3")],
    )
    names = [row.name for row in details.attribute_rows()]
    assert names[:3] == ["BrowseName", "DisplayName", "NodeClass"]
    assert names[-1] == "AccessLevel"


def test_layout_document_round_trip() -> None:
    document = LayoutDocument(
        name="default",
        dock_state={"window_state": "AAAA"},
        editor_state={"active_activity": "address_space"},
        active_activity="address_space",
    )
    restored = LayoutDocument.from_dict("default", document.to_dict())
    assert restored == document


def test_child_entry_label_prefers_display_name() -> None:
    assert ChildEntry("ns=2;s=X", "2:X", "X", "Variable").label() == "X (Variable)"
