"""``opcua-wb-write``: preview one value, metadata, restore or method change, then send it once.

It is the headless twin of the guarded **Write & call** page: the same previews
(``write_preview``/``metadata_write_preview``/``restore_preview``/``call_preview``, which
send nothing) and the same single senders behind a keyword-only ``WriteAuthority``. A
send needs **both** ``--confirm`` on this command **and** the machine-local master enable
the machine-local guarded-operations master enable (off by default); with either missing
the command stops before it connects and sends nothing. There is no retry and no rollback.
"""

from __future__ import annotations

import argparse
from typing import Any

from . import cli
from .models import (
    METADATA_ATTRIBUTES,
    CallResult,
    MetadataResult,
    WriteResult,
)
from .opcua.service import WorkbenchService

VALUE = "value"
METADATA = "metadata"
RESTORE = "restore"
CALL = "call"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-write",
        description=(
            "Preview one value write, metadata write, explicit restore or method call, and with "
            "--confirm send it once and read the result back."
        ),
        epilog=(
            "Nothing is sent without --confirm and the application setting \"Allow guarded "
            "operations\" enabled (off by default). Without --confirm the command only previews.\n"
            "A value is typed from the node's own DataType, a method's arguments from its "
            "InputArguments, a metadata write changes Description, DisplayName or BrowseName "
            "only, and an explicit restore writes back a value you read before.\n"
            "Exit codes: 0 the preview or the send succeeded, 1 the server refused or did not "
            "answer, 2 the input or the guard refused before anything was sent."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("what to change")
    target.add_argument("--node", metavar="NODEID", help="node to write, e.g. ns=2;s=Setpoint")
    target.add_argument(
        "--value",
        metavar="TEXT",
        help="value to write, typed from the node's own DataType (or the new metadata text)",
    )
    target.add_argument(
        "--metadata",
        metavar="ATTRIBUTE",
        help=f"write this metadata attribute instead of the Value: {', '.join(METADATA_ATTRIBUTES)}",
    )
    target.add_argument(
        "--restore",
        metavar="TEXT",
        help="explicit restore: write back this value that was read before, as a restore",
    )
    target.add_argument("--object", metavar="NODEID", help="object node of a method call")
    target.add_argument("--method", metavar="NODEID", help="method node to call")
    target.add_argument(
        "--argument",
        action="append",
        metavar="TEXT",
        default=[],
        help="one method argument, in the method's own order; repeat for several",
    )
    target.add_argument(
        "--json", action="store_true", help="print the preview and the result as a JSON document"
    )
    cli.add_guard_argument(parser)
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def kind_from_args(args: argparse.Namespace) -> str:
    """Which of the four operations this command line asks for; a mix is refused."""
    has_call = bool(args.method or args.argument)
    has_object = bool(args.object)
    if has_call and args.node:
        raise cli.CliError("--node and --method cannot be combined; name one operation.")
    if has_call and not (args.object and args.method):
        raise cli.CliError("A method call needs both --object and --method.")
    if has_call:
        if args.metadata or args.restore or args.value is not None:
            raise cli.CliError(
                "--method cannot be combined with --value, --metadata or --restore."
            )
        return CALL
    if has_object:
        raise cli.CliError("--object is only used together with --method.")
    if not args.node:
        raise cli.CliError(
            "Name --node (with --value, --metadata or --restore) or --object and --method."
        )
    if args.restore is not None and args.metadata:
        raise cli.CliError("--restore and --metadata cannot be combined.")
    if args.restore is not None:
        return RESTORE
    if args.metadata:
        if args.value is None:
            raise cli.CliError("A metadata write needs --value with the new text.")
        return METADATA
    if args.value is None:
        raise cli.CliError("A value write needs --value.")
    return VALUE


def preview_document(kind: str, preview: Any) -> dict[str, Any]:
    """The preview as a JSON-safe document (the same fields it shows in text)."""
    if kind == CALL:
        return {
            "object_id": preview.object_id,
            "method_id": preview.method_id,
            "argument_types": list(preview.argument_types),
            "argument_names": list(preview.argument_names),
            "argument_texts": list(preview.argument_texts),
            "problem": preview.problem,
            "warnings": list(preview.warnings),
            "describe": preview.describe(),
        }
    if kind == METADATA:
        return {
            "node_id": preview.node_id,
            "attribute": preview.attribute,
            "current_text": preview.current_text,
            "new_text": preview.new_text,
            "typed_name": preview.typed_name,
            "problem": preview.problem,
            "warnings": list(preview.warnings),
            "describe": preview.describe(),
        }
    write = preview.write if kind == RESTORE else preview
    document: dict[str, Any] = {
        "node_id": write.node_id,
        "data_type": write.data_type_name,
        "typed_name": write.typed_name,
        "new_text": write.new_text,
        "current_text": write.current_text,
        "value_rank": write.value_rank,
        "problem": write.problem,
        "warnings": list(write.warnings),
        "describe": preview.describe(),
    }
    if kind == RESTORE:
        document["previous_text"] = preview.previous_text
        document["previous_source"] = preview.previous_source
    return document


def result_document(kind: str, result: Any) -> dict[str, Any]:
    """The send's result as a JSON-safe document."""
    if kind == CALL:
        return {
            "object_id": result.object_id,
            "method_id": result.method_id,
            "outcome": result.outcome.value,
            "status": result.status,
            "outputs": list(result.outputs),
            "authority": result.authority,
            "notes": list(result.notes),
            "describe": result.describe(),
        }
    document: dict[str, Any] = {
        "node_id": result.node_id,
        "outcome": result.outcome.value,
        "status": result.status,
        "authority": result.authority,
        "notes": list(result.notes),
        "describe": result.describe(),
    }
    if kind == METADATA:
        document["attribute"] = result.attribute
    else:
        document["sent_text"] = result.sent_text
        document["read_back_text"] = result.read_back_text
        document["matches"] = result.matches
    return document


async def _preview(service: WorkbenchService, kind: str, args: argparse.Namespace) -> Any:
    if kind == CALL:
        return await service.call_preview(args.object, args.method, list(args.argument))
    if kind == METADATA:
        return await service.metadata_write_preview(args.node, args.metadata, args.value)
    if kind == RESTORE:
        return await service.restore_preview(args.node, args.restore)
    return await service.write_preview(args.node, args.value)


async def _send(
    service: WorkbenchService, kind: str, preview: Any, authority: Any
) -> WriteResult | MetadataResult | CallResult:
    if kind == CALL:
        return await service.invoke_method(preview, authorization=authority)
    if kind == METADATA:
        return await service.write_node_metadata(preview, authorization=authority)
    if kind == RESTORE:
        return await service.restore_node_value(preview, authorization=authority)
    return await service.write_node_value(preview, authorization=authority)


async def run(args: argparse.Namespace) -> int:
    kind = kind_from_args(args)
    authority = cli.require_guard(args) if args.confirm else None

    async def work(service: WorkbenchService) -> int:
        preview = await _preview(service, kind, args)
        if not preview.can_send:
            if args.json:
                cli.print_json(
                    cli.summary_document(
                        "write", kind=kind, sent=False, preview=preview_document(kind, preview)
                    )
                )
            else:
                print(preview.describe())
                print("Nothing was sent: the request could not be typed.")
            return cli.EXIT_USAGE
        if authority is None:
            if args.json:
                cli.print_json(
                    cli.summary_document(
                        "write", kind=kind, sent=False, preview=preview_document(kind, preview)
                    )
                )
            else:
                print(preview.describe())
                print("Preview only: nothing was sent. Pass --confirm to send it once.")
            return cli.EXIT_OK
        result = await _send(service, kind, preview, authority)
        ok = getattr(result, "wrote", False) or getattr(result, "called", False)
        if args.json:
            cli.print_json(
                cli.summary_document(
                    "write",
                    kind=kind,
                    sent=True,
                    preview=preview_document(kind, preview),
                    result=result_document(kind, result),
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
