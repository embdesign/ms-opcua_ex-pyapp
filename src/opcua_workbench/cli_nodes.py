"""``opcua-wb-nodes``: preview adding or deleting one node, then send it once.

It is the headless twin of the guarded **Node management** page: the same previews
(``node_add_preview``/``node_delete_preview``, which read only) and the same single
senders (one ``AddNodesItem`` or one ``DeleteNodesItem``). A send needs **both**
``--confirm`` and the machine-local guarded-operations master enable (off by default,
decided once in ``cli.require_guard``). A delete never cascades to children and a namespace-0 delete is refused
by the preview.
"""

from __future__ import annotations

import argparse
from typing import Any

from . import cli
from .models import SUPPORTED_NODE_CLASSES, NodeAddResult, NodeDeleteResult
from .opcua.service import WorkbenchService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-nodes",
        description=(
            "Preview adding one Object or Variable or deleting one node, and with --confirm send "
            "it once and read the result back."
        ),
        epilog=(
            "Nothing is sent without --confirm and the application setting \"Allow guarded "
            "operations\" enabled (off by default). Without --confirm the command only previews.\n"
            "An add creates an Object (BaseObjectType, Organizes) or a Variable "
            "(BaseDataVariableType, HasComponent) with one built-in scalar DataType and an "
            "explicit requested NodeId. A delete removes one node and its references; its "
            "children are not deleted, and a namespace-0 node is refused.\n"
            "Exit codes: 0 the preview or the send succeeded, 1 the server refused or did not "
            "answer, 2 the input or the guard refused before anything was sent."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--add", action="store_true", help="add one node")
    action.add_argument("--delete", metavar="NODEID", help="delete this one node")
    target = parser.add_argument_group("the node to add")
    target.add_argument("--parent", metavar="NODEID", help="parent node of the new node")
    target.add_argument("--browse-name", metavar="NAME", help="browse name of the new node")
    target.add_argument(
        "--node-class",
        choices=SUPPORTED_NODE_CLASSES,
        default="Object",
        help="class of the new node (default: Object)",
    )
    target.add_argument(
        "--node-id",
        metavar="NODEID",
        help="explicit requested NodeId of the new node in a server namespace, e.g. ns=2;s=NewValve",
    )
    target.add_argument(
        "--data-type",
        default="Double",
        metavar="NAME",
        help="built-in DataType of a new Variable (default: Double)",
    )
    target.add_argument(
        "--value",
        default="",
        metavar="TEXT",
        help="initial value of a new Variable, typed from --data-type",
    )
    parser.add_argument(
        "--json", action="store_true", help="print the preview and the result as a JSON document"
    )
    cli.add_guard_argument(parser)
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def check_add_arguments(args: argparse.Namespace) -> None:
    """A new node needs its parent and browse name; name what is missing."""
    missing = [
        flag
        for flag, value in (("--parent", args.parent), ("--browse-name", args.browse_name))
        if not str(value or "").strip()
    ]
    if missing:
        raise cli.CliError("Adding a node needs " + " and ".join(missing) + ".")


def preview_document(preview: Any) -> dict[str, Any]:
    if hasattr(preview, "requested_id"):
        return {
            "kind": "add",
            "parent_id": preview.parent_id,
            "browse_name": preview.qualified_browse_name(),
            "node_class": preview.node_class,
            "requested_id": preview.requested_id,
            "data_type": preview.data_type_name,
            "value": preview.value_text,
            "reference_type": preview.reference_type,
            "type_definition": preview.type_definition,
            "problem": preview.problem,
            "warnings": list(preview.warnings),
            "describe": preview.describe(),
        }
    return {
        "kind": "delete",
        "node_id": preview.node_id,
        "browse_name": preview.browse_name,
        "node_class": preview.node_class,
        "child_count": preview.child_count,
        "problem": preview.problem,
        "warnings": list(preview.warnings),
        "describe": preview.describe(),
    }


def result_document(result: Any) -> dict[str, Any]:
    if isinstance(result, NodeAddResult):
        return {
            "kind": "add",
            "parent_id": result.parent_id,
            "browse_name": result.browse_name,
            "outcome": result.outcome.value,
            "status": result.status,
            "added_id": result.added_id,
            "read_back": result.read_back,
            "authority": result.authority,
            "notes": list(result.notes),
            "describe": result.describe(),
        }
    assert isinstance(result, NodeDeleteResult)
    return {
        "kind": "delete",
        "node_id": result.node_id,
        "outcome": result.outcome.value,
        "status": result.status,
        "read_back": result.read_back,
        "authority": result.authority,
        "notes": list(result.notes),
        "describe": result.describe(),
    }


async def run(args: argparse.Namespace) -> int:
    adding = bool(args.add)
    if adding:
        check_add_arguments(args)
    authority = cli.require_guard(args) if args.confirm else None

    async def work(service: WorkbenchService) -> int:
        if adding:
            preview = await service.node_add_preview(
                parent_id=args.parent,
                browse_name=args.browse_name,
                node_class=args.node_class,
                requested_id=args.node_id or "",
                data_type_name=args.data_type,
                value_text=args.value or "",
            )
        else:
            preview = await service.node_delete_preview(args.delete)
        if not preview.can_send:
            if args.json:
                cli.print_json(
                    cli.summary_document(
                        "nodes", sent=False, preview=preview_document(preview)
                    )
                )
            else:
                print(preview.describe())
                print("Nothing was sent: the request was refused before sending.")
            return cli.EXIT_USAGE
        if authority is None:
            if args.json:
                cli.print_json(
                    cli.summary_document(
                        "nodes", sent=False, preview=preview_document(preview)
                    )
                )
            else:
                print(preview.describe())
                print("Preview only: nothing was sent. Pass --confirm to send it once.")
            return cli.EXIT_OK
        if adding:
            result: Any = await service.add_node(preview, authorization=authority)
        else:
            result = await service.delete_node(preview, authorization=authority)
        ok = getattr(result, "added", False) or getattr(result, "deleted", False)
        if args.json:
            cli.print_json(
                cli.summary_document(
                    "nodes",
                    sent=True,
                    preview=preview_document(preview),
                    result=result_document(result),
                )
            )
        else:
            print(preview.describe())
            print(result.describe())
        return cli.EXIT_OK if ok else cli.EXIT_FAILED

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
