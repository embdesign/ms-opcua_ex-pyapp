"""Sequence documents: parse, refuse what this build cannot run, and dry-run."""

from __future__ import annotations

import json

import pytest

from opcua_workbench.errors import SequenceError
from opcua_workbench.sequence_document import (
    SEQUENCE_FORMAT,
    SEQUENCE_VERSION,
    load_sequence,
    parse_sequence,
    substitute,
)


def _document(**overrides) -> dict:
    base = {
        "format": SEQUENCE_FORMAT,
        "version": SEQUENCE_VERSION,
        "name": "demo",
        "inputs": {"setpoint": "ns=2;s=Setpoint", "level": 12.5},
        "preconditions": [{"kind": "assert", "id": "ready", "node_id": "${setpoint}", "expected": 10}],
        "gate": {
            "on": {"kind": "call", "id": "acquire", "node_id": "ns=2;s=Line1", "method_node_id": "ns=2;s=Lock"},
            "off": {"kind": "call", "id": "release", "node_id": "ns=2;s=Line1", "method_node_id": "ns=2;s=Lock"},
            "verify": {"kind": "call", "id": "held", "node_id": "ns=2;s=Line1", "method_node_id": "ns=2;s=Lock"},
        },
        "steps": [
            {"kind": "delay", "id": "wait", "seconds": 0.5},
            {"kind": "write", "id": "set", "node_id": "${setpoint}", "value": "${level}"},
            {"kind": "expect", "id": "check", "node_id": "${setpoint}", "expected": "${level}", "tolerance": 0.05},
        ],
    }
    base.update(overrides)
    return base


def test_a_document_parses_with_inputs_gate_and_steps() -> None:
    document = parse_sequence(_document())
    assert document.name == "demo"
    assert document.inputs == {"setpoint": "ns=2;s=Setpoint", "level": "12.5"}
    assert document.has_gate is True
    assert [step.id for step in document.steps] == ["wait", "set", "check"]
    assert document.steps[2].tolerance == 0.05
    assert document.preconditions[0].optional is False


def test_inputs_are_substituted_and_a_missing_one_is_refused() -> None:
    assert substitute("${setpoint}/x", {"setpoint": "ns=2;s=A"}) == "ns=2;s=A/x"
    with pytest.raises(SequenceError) as excinfo:
        substitute("${nope}", {"setpoint": "ns=2;s=A"})
    assert "no value" in str(excinfo.value)


def test_operator_values_override_the_defaults_and_unknown_inputs_are_refused() -> None:
    document = parse_sequence(_document())
    merged = document.resolve({"level": 7})
    assert merged["level"] == "7"
    assert merged["setpoint"] == "ns=2;s=Setpoint"
    with pytest.raises(SequenceError) as excinfo:
        document.resolve({"brand_new": "1"})
    assert "declares no input" in str(excinfo.value)


def test_a_dry_run_describes_every_step_and_promises_nothing_was_sent() -> None:
    lines = parse_sequence(_document()).dry_run()
    text = "\n".join(lines)
    assert "demo" in text
    assert "precondition: assert ns=2;s=Setpoint == 10" in text
    assert "gate on:" in text and "gate off (always, even after a failure):" in text
    assert "1. wait [delay] wait 0.5 s" in text
    assert "2. set [write] write 12.5 to ns=2;s=Setpoint" in text
    assert "3. check [expect] expect ns=2;s=Setpoint == 12.5 ±0.05 (must match)" in text
    assert lines[-1].startswith("A dry run sends nothing.")


def test_a_foreign_format_and_a_newer_version_are_refused_by_name() -> None:
    with pytest.raises(SequenceError) as foreign:
        parse_sequence(_document(format="opcua-explorer-sequence"))
    assert "is not an opcua-workbench-sequence document" in str(foreign.value)

    with pytest.raises(SequenceError) as newer:
        parse_sequence(_document(version=SEQUENCE_VERSION + 1))
    assert "written by a newer build" in str(newer.value)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"steps": []}, "at least one step"),
        ({"steps": [{"kind": "browse", "id": "x"}]}, "this build runs only"),
        ({"steps": [{"kind": "delay", "id": "w", "seconds": 0}]}, "positive 'seconds'"),
        ({"steps": [{"kind": "write", "id": "w", "node_id": "ns=2;s=A"}]}, "needs a 'value'"),
        (
            {"steps": [{"kind": "expect", "id": "e", "node_id": "ns=2;s=A"}]},
            "needs an 'expected' value",
        ),
        (
            {"steps": [{"kind": "call", "id": "c", "node_id": "ns=2;s=A"}]},
            "needs 'method_node_id' or 'method_name'",
        ),
        (
            {
                "steps": [
                    {"kind": "call", "id": "c", "node_id": "ns=2;s=A", "method_name": "2:Run"}
                ]
            },
            "method_name",
        ),
        (
            {"steps": [{"kind": "write", "id": "w", "path": ["2:A"], "value": 1}]},
            "browse 'path'",
        ),
        (
            {"steps": [{"kind": "delay", "id": "w", "seconds": 1}, {"kind": "delay", "id": "w", "seconds": 1}]},
            "share the id",
        ),
    ],
)
def test_a_document_this_build_cannot_run_is_refused_by_name(overrides, expected) -> None:
    with pytest.raises(SequenceError) as excinfo:
        parse_sequence(_document(**overrides))
    assert expected in str(excinfo.value)


def test_gate_features_that_are_not_implemented_are_refused_not_ignored() -> None:
    with pytest.raises(SequenceError) as keepalive:
        parse_sequence(
            _document(
                gate={
                    "on": {"kind": "call", "id": "a", "node_id": "o", "method_node_id": "m"},
                    "off": {"kind": "call", "id": "b", "node_id": "o", "method_node_id": "m"},
                    "keepalive": {"kind": "call", "id": "c", "node_id": "o", "method_node_id": "m"},
                    "every_s": 5,
                }
            )
        )
    assert "no keepalive support" in str(keepalive.value)

    with pytest.raises(SequenceError) as half:
        parse_sequence(
            _document(
                gate={"on": {"kind": "call", "id": "a", "node_id": "o", "method_node_id": "m"}}
            )
        )
    assert "needs both 'on' and 'off'" in str(half.value)

    with pytest.raises(SequenceError) as write_gate:
        parse_sequence(
            _document(
                gate={
                    "on": {"kind": "write", "id": "a", "node_id": "o", "value": 1},
                    "off": {"kind": "call", "id": "b", "node_id": "o", "method_node_id": "m"},
                }
            )
        )
    assert "a gate is taken and released by a method call" in str(write_gate.value)

    with pytest.raises(SequenceError) as continue_on_failure:
        parse_sequence(
            _document(
                gate={
                    "on": {"kind": "call", "id": "a", "node_id": "o", "method_node_id": "m"},
                    "off": {"kind": "call", "id": "b", "node_id": "o", "method_node_id": "m"},
                    "on_failure": "continue",
                }
            )
        )
    assert "aborts on the first failed step" in str(continue_on_failure.value)


def test_a_sequence_without_a_gate_is_allowed_and_says_so() -> None:
    document = parse_sequence(_document(gate=None))
    assert document.has_gate is False
    assert "gate on:" not in "\n".join(document.dry_run())


def test_scalars_are_rendered_as_the_parsers_expect() -> None:
    document = parse_sequence(
        _document(inputs={"flag": True, "whole": 3.0, "text": "on"})
    )
    assert document.inputs == {"flag": "true", "whole": "3", "text": "on"}


def test_a_missing_or_broken_file_is_reported_by_name(tmp_path) -> None:
    with pytest.raises(SequenceError) as missing:
        load_sequence(tmp_path / "nowhere.json")
    assert "There is no sequence file at" in str(missing.value)

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(SequenceError) as bad:
        load_sequence(broken)
    assert "is not valid JSON" in str(bad.value)

    good = tmp_path / "good.json"
    good.write_text(json.dumps(_document()), encoding="utf-8")
    assert load_sequence(good).name == "demo"
