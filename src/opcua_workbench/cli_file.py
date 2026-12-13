"""Headless device files: the ``opcua-wb-file`` command.

Reads one OPC UA ``FileType`` object into a local file, or replaces it with a
local file — the latter only with ``--confirm`` **and** the guarded-operations
master enable in the persisted settings — through the same service the
**Write & call** page uses (``OpcUaService.read_device_file`` /
``write_device_file``). The transfer is bounded and chunked, each chunk is one
method call sent exactly once, nothing is retried, and an upload reads a bounded
prefix back as evidence.

A read stores nothing on the device, so it needs no confirmation and no master
enable; a write does, and without either the command stops before it even
connects.

Exit codes: ``0`` the transfer passed, ``1`` a connection/session failure,
``2`` unusable arguments or a refused upload (empty, too large, unconfirmed or
unguarded), ``3`` a failed or unknown transfer.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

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
from .defaults import DEFAULT_FILE_CHUNK_BYTES, MAX_FILE_TRANSFER_BYTES
from .errors import OpcUaWorkbenchError
from .models import STATUS_PASSED, FileTransfer
from .opcua.client_service import OpcUaService
from .opcua.node_ids import normalise_node_id

FORMAT = "opcua-wb-file"
FORMAT_VERSION = 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-file",
        description="Read a device file (OPC UA FileType) to a local file, or replace it with one.",
        epilog=(
            "Examples:\n"
            "  opcua-wb-file --endpoint opc.tcp://192.168.1.100:4840 --node ns=2;s=DeviceConfig "
            "--output config.bin\n"
            "  opcua-wb-file --endpoint opc.tcp://plc:4840 --node ns=2;s=DeviceConfig "
            "--input config.bin --confirm\n"
            "\n"
            "A read stores nothing on the device. A write replaces the device file and is only sent\n"
            "with --confirm AND the guarded-operations master enable (Settings →\n"
            "'Allow guarded operations'); each chunk is one method call, sent once and never retried.\n"
            "Passwords are read from --password-env or prompted on a terminal; they are never accepted\n"
            "as command-line arguments."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    target = parser.add_argument_group("target")
    target.add_argument("--endpoint", required=True, help="OPC UA endpoint URL, e.g. opc.tcp://192.168.1.100:4840")
    target.add_argument("--node", required=True, metavar="NODEID", help="NodeId of the FileType object")
    direction = parser.add_mutually_exclusive_group(required=True)
    direction.add_argument("--output", metavar="PATH", help="write the device file to this local file")
    direction.add_argument("--input", metavar="PATH", help="replace the device file with this local file")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="required with --input; without it nothing is sent",
    )
    parser.add_argument(
        "--chunk-bytes",
        type=int,
        default=DEFAULT_FILE_CHUNK_BYTES,
        metavar="N",
        help=f"bytes per Read/Write call (default: {DEFAULT_FILE_CHUNK_BYTES})",
    )
    parser.add_argument("--json", action="store_true", help="print a versioned JSON document")

    add_connection_arguments(parser)
    add_output_arguments(parser)
    return parser


def _master_enabled() -> bool:
    """The persisted master enable, read once per guarded call.

    Seam for tests: a unit test flips this function instead of writing a real
    settings file. The value itself lives in ``AppSettings`` — the same setting
    the **Write & call** page's device-file send follows.
    """
    return AppSettings.load().guarded_operations_enabled


def _require_master_enable() -> None:
    """Refuse a guarded device-file upload while the master enable is off.

    The headless twin of the page's gate: an upload needs the setting **in
    addition to** ``--confirm``. A refused upload sends nothing and names the
    setting that owns it. A download never reaches this function.
    """
    if _master_enabled():
        return
    raise CliError(
        "Replacing a device file changes what the device holds and is a guarded operation: "
        "turn on Settings → 'Allow guarded operations' (guarded_operations_enabled) to allow "
        "it; nothing was sent."
    )


def _print_transfer(transfer: FileTransfer, *, as_json: bool, output: str) -> None:
    if as_json:
        document = {"format": FORMAT, "version": FORMAT_VERSION, "transfer": transfer.to_dict()}
        if output:
            document["output_file"] = str(output)
        print(json.dumps(document, indent=2, ensure_ascii=False, default=str))
        return
    print(transfer.summary_text())
    if output:
        print(f"  written to: {output}")
    print(f"  sha256    : {transfer.sha256 or '-'}")
    if transfer.authorization is not None:
        print(f"  authority : {transfer.authorization.describe()}")


async def _run(args: argparse.Namespace) -> int:
    # The gate: a write names its confirmation and the master enable before
    # anything connects. A read stores nothing and needs neither.
    if args.output and args.confirm:
        raise CliError("--confirm only applies to --input; a read stores nothing on the device.")
    if args.input:
        if not args.confirm:
            raise CliError(
                "--input replaces the device file; repeat the command with --confirm to allow it."
            )
        _require_master_enable()
    payload = b""
    if args.input:
        try:
            payload = Path(args.input).read_bytes()
        except OSError as exc:
            raise CliError(f"Could not read {args.input}: {exc}") from exc
        if not payload:
            raise CliError(f"{args.input} is empty; nothing was sent.")
        if len(payload) > MAX_FILE_TRANSFER_BYTES:
            raise CliError(
                f"{len(payload)} bytes exceed the {MAX_FILE_TRANSFER_BYTES}-byte limit of one "
                "transfer; nothing was sent."
            )

    settings = settings_from_args(args)
    trust_store = TrustStore(args.trust_store) if args.trust_store else TrustStore()
    service = OpcUaService(trust_store=trust_store)
    progress = ProgressPrinter(sys.stderr, quiet=args.quiet)
    if settings.is_secure:
        await approve_server_certificate(service, settings, args, trust_store, progress)
    node_id = normalise_node_id(args.node)
    await service.connect(settings)
    try:
        if args.input:
            progress.note(f"Writing {len(payload)} byte(s) to {node_id}")
            transfer = await service.write_device_file(
                node_id, payload, chunk_bytes=int(args.chunk_bytes), reference="opcua-wb-file"
            )
        else:
            progress.note(f"Reading the file of {node_id}")
            transfer = await service.read_device_file(
                node_id, chunk_bytes=int(args.chunk_bytes), reference="opcua-wb-file"
            )
    finally:
        await service.shutdown()

    if args.output:
        try:
            Path(args.output).write_bytes(transfer.data)
        except OSError as exc:
            raise CliError(f"Could not write {args.output}: {exc}") from exc
    _print_transfer(transfer, as_json=args.json, output=str(args.output or ""))
    return EXIT_OK if transfer.status == STATUS_PASSED else EXIT_INVALID_OUTPUT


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
