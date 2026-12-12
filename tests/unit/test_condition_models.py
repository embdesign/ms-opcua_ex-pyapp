"""Condition-state facts: what is exposed, and what is only named."""

from __future__ import annotations

from opcua_workbench.models import ConditionState, describe_condition_value


def test_an_absent_fact_is_named_not_false() -> None:
    assert describe_condition_value(None) == "not exposed"
    assert describe_condition_value(True) == "true"
    assert describe_condition_value(False) == "false"


def test_the_four_standard_facts_are_always_listed() -> None:
    state = ConditionState("ns=2;s=Alarm")
    assert [name for name, _value in state.facts()] == [
        "AckedState",
        "ConfirmedState",
        "EnabledState",
        "Retain",
    ]
    assert not state.exposes_any_state()


def test_a_read_state_keeps_each_value_separately() -> None:
    state = ConditionState("ns=2;s=Alarm", browse_name="2:Alarm", acked=False, enabled=True, retain=False)
    assert state.exposes_any_state()
    assert state.line() == (
        "2:Alarm — AckedState: false, ConfirmedState: not exposed, EnabledState: true, Retain: false"
    )


def test_the_label_falls_back_to_the_node_id() -> None:
    assert ConditionState("ns=2;s=Alarm").label() == "ns=2;s=Alarm"
    assert ConditionState("ns=2;s=Alarm", browse_name="2:Alarm").label() == "2:Alarm"


def test_problems_are_reported_verbatim() -> None:
    state = ConditionState(
        "ns=2;s=Alarm", problems=("ConfirmedState is not exposed by this node.",)
    )
    assert state.problem_text() == "ConfirmedState is not exposed by this node."
    assert ConditionState("ns=2;s=Alarm").problem_text() == ""
