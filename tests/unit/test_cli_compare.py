"""``opcua-wb-compare``: offline comparison of two saved snapshots (no network)."""

from __future__ import annotations

import json
from pathlib import Path

from opcua_workbench import cli, cli_compare
from opcua_workbench.exporters import ADDRESS_SPACE_FORMAT, COMPARISON_FORMAT, write_address_space
from opcua_workbench.models import AddressSpace, NamespaceEntry, NodeRecord, TraversalConfig


def _space(value: str, *, extra: bool = False) -> AddressSpace:
    nodes = {
        "ns=2;s=Line1": NodeRecord(
            node_id="ns=2;s=Line1", browse_name="2:Line1", node_class="Object", depth=0
        ),
        "ns=2;s=Temperature": NodeRecord(
            node_id="ns=2;s=Temperature",
            browse_name="2:Temperature",
            node_class="Variable",
            data_type="i=11",
            value_text=value,
            depth=1,
        ),
    }
    if extra:
        nodes["ns=2;s=Added"] = NodeRecord(
            node_id="ns=2;s=Added", browse_name="2:Added", node_class="Variable", depth=1
        )
    return AddressSpace(
        endpoint_url="opc.tcp://demo:4840",
        roots=["ns=2;s=Line1"],
        nodes=nodes,
        namespaces=[
            NamespaceEntry(index=0, uri="http://opcfoundation.org/UA/"),
            NamespaceEntry(index=2, uri="urn:demo"),
        ],
        config=TraversalConfig(start_node_ids=["ns=2;s=Line1"], include_values=True),
    )


def _write(tmp_path, name: str, space: AddressSpace) -> str:
    path = tmp_path / name
    write_address_space(path, space)
    return str(path)


def test_two_identical_snapshots_have_no_differences(tmp_path, capsys) -> None:
    reference = _write(tmp_path, "a.json", _space("21.5"))
    candidate = _write(tmp_path, "b.json", _space("21.5"))
    code = cli_compare.main(["--reference", reference, "--candidate", candidate])
    assert code == cli.EXIT_OK
    output = capsys.readouterr().out
    assert "0 changed" in output
    assert "· like-for-like" in output
    assert "NOT like-for-like" not in output


def test_a_changed_value_is_a_difference_and_exits_one(tmp_path, capsys) -> None:
    reference = _write(tmp_path, "a.json", _space("21.5"))
    candidate = _write(tmp_path, "b.json", _space("22.0"))
    code = cli_compare.main(["--reference", reference, "--candidate", candidate])
    assert code == cli.EXIT_FAILED
    output = capsys.readouterr().out
    assert "Changed: urn:demo|s=Temperature.value" in output
    assert "'21.5'" in output and "'22.0'" in output

    quiet = cli_compare.main(
        ["--reference", reference, "--candidate", candidate, "--no-values"]
    )
    assert quiet == cli.EXIT_OK


def test_an_extra_node_is_a_difference_of_its_own_kind(tmp_path, capsys) -> None:
    reference = _write(tmp_path, "a.json", _space("21.5"))
    candidate = _write(tmp_path, "b.json", _space("21.5", extra=True))
    code = cli_compare.main(["--reference", reference, "--candidate", candidate])
    assert code == cli.EXIT_FAILED
    assert "Only in candidate: urn:demo|s=Added" in capsys.readouterr().out


def test_the_report_is_written_and_the_json_mode_prints_the_document(tmp_path, capsys) -> None:
    reference = _write(tmp_path, "a.json", _space("21.5"))
    candidate = _write(tmp_path, "b.json", _space("22.0"))
    report = tmp_path / "report.json"
    code = cli_compare.main(
        [
            "--reference",
            reference,
            "--candidate",
            candidate,
            "--output",
            str(report),
            "--json",
        ]
    )
    assert code == cli.EXIT_FAILED
    printed = json.loads(capsys.readouterr().out)
    assert printed["format"] == COMPARISON_FORMAT
    written = json.loads(report.read_text(encoding="utf-8"))
    assert written == printed

    reference_document = json.loads(Path(reference).read_text(encoding="utf-8"))
    assert reference_document["format"] == ADDRESS_SPACE_FORMAT


def test_a_missing_or_foreign_file_is_a_usage_refusal(tmp_path, capsys) -> None:
    good = _write(tmp_path, "a.json", _space("21.5"))
    missing = cli_compare.main(
        ["--reference", str(tmp_path / "nope.json"), "--candidate", good]
    )
    assert missing == cli.EXIT_USAGE
    assert "nope.json" in capsys.readouterr().err

    foreign = tmp_path / "notes.txt"
    foreign.write_text("not a snapshot", encoding="utf-8")
    refused = cli_compare.main(["--reference", str(foreign), "--candidate", good])
    assert refused == cli.EXIT_USAGE

    bad_report = cli_compare.main(
        ["--reference", good, "--candidate", good, "--output", str(tmp_path / "report.txt")]
    )
    assert bad_report == cli.EXIT_USAGE
    assert ".json" in capsys.readouterr().err


def test_the_parser_defaults_compare_values_and_references() -> None:
    args = cli_compare.build_parser().parse_args(
        ["--reference", "a.json", "--candidate", "b.json"]
    )
    config = cli_compare.comparison_config_from_args(args)
    assert config.compare_values is True
    assert config.compare_references is True
    assert config.compare_descriptions is False
