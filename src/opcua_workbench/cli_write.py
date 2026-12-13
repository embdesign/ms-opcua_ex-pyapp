"""Headless guarded write: the ``opcua-wb-write`` command.

One variable and one value, sent exactly once through the same
:mod:`opcua_workbench.opcua.write_service` path the **Write & call** page uses.
The command always previews first (the server's DataType/ValueRank are read and
the text is parsed), sends only when ``--confirm`` is given **and** the
guarded-operations master enable is on in the persisted settings, reads the
value back and optionally restores the previous value as one further verified
write. There is no retry and no batch.

Exit codes: ``0`` the write (and restore, when requested) passed, ``1``
connection/session failure, ``2`` unusable arguments, a refused preview or an
unguarded send, ``3`` the write was sent but failed or its effect could not be
verified.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from . import __version__
from .cli import (
    EXIT_FAILED,
    EXIT_INVALID_OUTPUT,
    EXIT_OK,
    EXIT_USAGE,
    CliError,
    ProgressPrinter,
    _configure_logging,
    add_connection_arguments,
    add_output_arguments,
    approve_server_certificate,
    settings_from_args,
)
from .config import AppSettings, TrustStore
from .errors import OpcUaWorkbenchError
from .models import STATUS_PASSED
from .opcua.client_service import OpcUaService
from .opcua.node_ids import normalise_node_id

FORMAT = "opcua-wb-write"
FORMAT_VERSION = 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-write",
        description=(
            "Preview and then send exactly one OPC UA variable write, with a read-back and an optional restore."
        ),
        epilog=(
            "Examples:\n"
            "  opcua-wb-write --endpoint opc.tcp://plc:4840 --node ns=2;s=Temperature --value 42.5\n"
            "  opcua-wb-write --endpoint opc.tcp://plc:4840 --node ns=2;s=Temperature --value 42.5 --confirm\n"
            "  opcua-wb-write --endpoint opc.tcp://plc:4840 --node ns=2;s=Setpoint --value 12 --confirm --restore\n"
            "\n"
            "Without --confirm the value is only validated and nothing is sent. A send also needs\n"
            "the guarded-operations master enable (Settings → 'Allow guarded operations'), because\n"
            "it changes what the server holds. The write is one request, read back and never retried.\n"
            "Passwords are read from --password-env or prompted, never from argv."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    target = parser.add_argument_group("target")
    target.add_argument("--endpoint", required=True, help="OPC UA endpoint URL, e.g. opc.tcp://192.168.1.100:4840")
    target.add_argument("--node", required=True, metavar="NODEID", help="NodeId of the variable to write")
    target.add_argument("--value", required=True, metavar="TEXT", help="new value, parsed with the server's DataType")
    target.add_argument(
        "--restore",
        action="store_true",
        help="after a successful write, write the previous value back (one further verified write)",
    )
    target.add_argument(
        "--confirm",
        action="store_true",
        help="required to send; without it the command previews the write and sends nothing",
    )
    parser.add_argument("--json", action="store_true", help="print a versioned JSON document")

    add_connection_arguments(parser)
    add_output_arguments(parser)
    return parser


def _master_enabled() -> bool:
    """The persisted master enable, read once per guarded call.

    Seam for tests: a unit test flips this function instead of writing a real
    settings file. The value itself lives in ``AppSettings`` — the same setting
    the **Write & call** page's send buttons follow.
    """
    return AppSettings.load().guarded_operations_enabled


def _require_master_enable() -> None:
    """Refuse a guarded write while the master enable is off.

    The headless twin of the page's gate: a send needs the setting **in addition
    to** ``--confirm``. A refused write sends nothing and names the setting that
    owns it.
    """
    if _master_enabled():
        return
    raise CliError(
        "A write changes what the server holds and is a guarded operation: turn on "
        "Settings → 'Allow guarded operations' (guarded_operations_enabled) to allow it; "
        "nothing was sent."
    )


def _write_document(result: Any) -> dict[str, Any]:
    write = result.write
    restore = result.restore
    return {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "status": result.status,
        "detail": result.summary_text(),
        "write": {
            "node_id": write.node_id,
            "status": write.status,
            "detail": write.detail,
            "sent": write.sent,
            "write_status_code": write.write_status_code,
            "read_back_value": write.read_back_value,
            "read_back_status_code": write.read_back_status_code,
            "previous_value": write.previous_value,
        },
        "restore": None
        if restore is None
        else {
            "node_id": restore.node_id,
            "status": restore.status,
            "detail": restore.detail,
            "sent": restore.sent,
            "written_value": restore.written_value,
            "read_back_value": restore.read_back_value,
            "read_back_status_code": restore.read_back_status_code,
        },
    }


def _print_inspection(inspection: Any) -> None:
    print(f"Preview: {inspection.detail}")
    if inspection.preview:
        print(f"Parsed:  {inspection.preview}")
    if inspection.data_type_label:
        print(f"DataType: {inspection.data_type_label} (ValueRank {inspection.value_rank})")


def _print_result(document: dict[str, Any]) -> None:
    print(f"Write: {document['write']['status']} — {document['write']['detail']}")
    print(f"  sent:      {document['write']['sent']}")
    print(f"  write:     {document['write']['write_status_code'] or '-'}")
    print(f"  read back: {document['write']['read_back_value']} ({document['write']['read_back_status_code'] or '-'})")
    print(f"  previous:  {document['write']['previous_value'] or '-'}")
    if document["restore"] is not None:
        restore = document["restore"]
        print(f"Restore: {restore['status']} — {restore['detail']}")
        print(f"  read back: {restore['read_back_value']} ({restore['read_back_status_code'] or '-'})")


async def _run(args: argparse.Namespace) -> int:
    # The gate comes before anything else a send needs: an unguarded --confirm
    # never even opens a connection.
    if args.confirm:
        _require_master_enable()
    settings = settings_from_args(args)
    node_id = normalise_node_id(args.node)
    trust_store = TrustStore(args.trust_store) if args.trust_store else TrustStore()
    service = OpcUaService(trust_store=trust_store)
    progress = ProgressPrinter(sys.stderr, quiet=args.quiet)
    try:
        if settings.is_secure:
            await approve_server_certificate(service, settings, args, trust_store, progress)
        await service.connect(settings)
        inspection = await service.write_preview(node_id, args.value)
        if not inspection.ok:
            print(f"Refused: {inspection.detail}", file=sys.stderr)
            if args.json:
                print(
                    json.dumps(
                        {"format": FORMAT, "version": FORMAT_VERSION, "sent": False, "detail": inspection.detail},
                        indent=2,
                    )
                )
            return EXIT_USAGE
        if not args.confirm:
            _print_inspection(inspection)
            print("Nothing was sent. Re-run with --confirm to send this exact write.", file=sys.stderr)
            return EXIT_USAGE

        result = await service.write_node_value(
            node_id,
            args.value,
            restore_previous=args.restore,
            reference="opcua-wb-write",
        )
    finally:
        await service.shutdown()

    document = _write_document(result)
    if args.json:
        print(json.dumps(document, indent=2, ensure_ascii=False, default=str))
    else:
        _print_inspection(inspection)
        _print_result(document)
    return EXIT_OK if document["status"] == STATUS_PASSED else EXIT_INVALID_OUTPUT


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _configure_logging(args)
    try:
        return asyncio.run(_run(args))
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except OpcUaWorkbenchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        return EXIT_FAILED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
