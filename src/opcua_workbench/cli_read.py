"""``opcua-wb-read``: read the attributes of one or more nodes, headless.

It is the headless twin of the Inspector: the same ``WorkbenchService.read_node_details``
read, the same per-attribute status. A node the server refuses is reported with its
StatusCode and the process exits 1 instead of pretending the read succeeded.
"""

from __future__ import annotations

import argparse

from . import cli
from .models import NodeDetails, isoformat
from .opcua.service import WorkbenchService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-read",
        description=(
            "Connect once and read the attributes the Inspector shows for one or more nodes, "
            "with the status of each attribute."
        ),
        epilog=(
            "Each --node is read once; a node the server refuses is printed with its StatusCode "
            "and makes the exit code 1.\n"
            "Passwords come from --password-env or an interactive prompt, never from the "
            "command line."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("read")
    target.add_argument(
        "--node",
        action="append",
        required=True,
        metavar="NODEID",
        help="NodeId to read; repeat for several nodes, for example --node i=85 --node ns=2;s=Line1",
    )
    target.add_argument("--json", action="store_true", help="print the reads as a JSON document")
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def node_read_document(details: NodeDetails) -> dict[str, object]:
    """One node read as a JSON-safe document."""
    return {
        "node_id": details.node_id,
        "status": details.status,
        "node_class": details.node_class,
        "browse_name": details.browse_name,
        "display_name": details.display_name,
        "data_type": details.data_type,
        "value_rank": details.value_rank,
        "value": details.value_text,
        "description": details.description,
        "source_timestamp": isoformat(details.source_timestamp),
        "server_timestamp": isoformat(details.server_timestamp),
        "attributes": [
            {"name": item.name, "value": item.value, "status": item.status}
            for item in details.attribute_rows()
        ],
        "notes": list(details.notes),
    }


def detail_lines(details: NodeDetails) -> list[str]:
    """The readable text for one node: its class, every attribute and its status."""
    head = details.node_id + (f" ({details.node_class})" if details.node_class else "")
    lines = [head]
    for attribute in details.attribute_rows():
        if attribute.available:
            lines.append(f"  {attribute.name}: {attribute.value}")
        else:
            shown = attribute.value or "not read"
            lines.append(f"  {attribute.name}: {shown} [{attribute.status}]")
    if details.value_text:
        lines.append(f"  Value: {details.value_text} [{details.status}]")
    if details.source_timestamp is not None:
        lines.append(f"  SourceTimestamp: {isoformat(details.source_timestamp)}")
    for note in details.notes:
        lines.append(f"  note: {note}")
    return lines


async def run(args: argparse.Namespace) -> int:
    node_ids = [str(item).strip() for item in args.node if str(item).strip()]
    if not node_ids:
        raise cli.CliError("Name at least one --node to read.")

    async def work(service: WorkbenchService) -> int:
        reads: list[NodeDetails] = []
        failed = False
        for node_id in node_ids:
            details = await service.read_node_details(node_id)
            reads.append(details)
            if details.status != "Good":
                failed = True
        if args.json:
            cli.print_json(
                cli.summary_document(
                    "read",
                    reads=[node_read_document(details) for details in reads],
                )
            )
        else:
            for details in reads:
                print("\n".join(detail_lines(details)))
                print()
        return cli.EXIT_FAILED if failed else cli.EXIT_OK

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
