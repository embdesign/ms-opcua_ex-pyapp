"""``opcua-wb-sequence``: run one operator-written sequence document headlessly.

The command is an adapter, not a second implementation: it loads a
``*.opcua-sequence.json`` document with the same parser the **Sequences** page
uses, connects through ``OpcUaService`` (same certificate approval rules as
``opcua-wb-export``) and calls ``OpcUaService.run_sequence()``. Every step is
printed with its StatusCode and read-back result; nothing is retried and no
device is hard-coded.

Running a sequence for real is a guarded operation: it needs ``--confirm``
**and** the guarded-operations master enable in the persisted settings. A
``--dry-run`` resolves every target and type, sends nothing, and stays available
while the enable is off.

Exit codes: ``0`` sequence passed, ``1`` a step failed, ``2`` usage/document
error or an unguarded run. A dry run sends nothing and uses the same codes: a
document that cannot be resolved fails with ``1``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from . import __version__
from .cli import (
    EXIT_FAILED,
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
from .models import STATUS_PASSED, SequenceRun, SequenceStepResult
from .opcua.client_service import OpcUaService
from .sequence_document import SequenceDocumentError, load_sequence_file


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-sequence",
        description=(
            "Run an operator-written OPC UA sequence document (preconditions, optional gate, body). "
            "Each step is sent once, read back where the document asks for it, and reported."
        ),
        epilog=(
            "Examples:\n"
            "  opcua-wb-sequence examples/demo-01-write-readback.opcua-sequence.json "
            "--endpoint opc.tcp://plc:4840 --dry-run\n"
            "  opcua-wb-sequence examples/demo-01-write-readback.opcua-sequence.json "
            "--endpoint opc.tcp://plc:4840 --input setpoint=21.5 --confirm\n"
            "\n"
            "A --dry-run resolves every node, DataType and method signature and sends nothing; it is\n"
            "always available. A real run sends what the document asks for and needs --confirm AND\n"
            "the guarded-operations master enable (Settings → 'Allow guarded operations').\n"
            "Passwords are read from --password-env or prompted on a terminal."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    target = parser.add_argument_group("sequence and target")
    target.add_argument("sequence", metavar="SEQUENCE", help="path to a *.opcua-sequence.json document")
    target.add_argument("--endpoint", required=True, help="OPC UA endpoint URL, e.g. opc.tcp://192.168.1.100:4840")
    target.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="value for a ${name} placeholder (repeatable; overrides the document's own default)",
    )

    run = parser.add_argument_group("run")
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="resolve every node, DataType and method signature and send nothing",
    )
    run.add_argument(
        "--confirm",
        action="store_true",
        help="required for a real run; without it the sequence is refused and nothing is sent",
    )

    add_connection_arguments(parser)
    add_output_arguments(parser)

    output = parser.add_argument_group("output")
    output.add_argument("--json", metavar="FILE", help="write the run (steps, StatusCodes, gate state) as JSON")
    return parser


def _master_enabled() -> bool:
    """The persisted master enable, read once per guarded call.

    Seam for tests: a unit test flips this function instead of writing a real
    settings file. The value itself lives in ``AppSettings`` — the same setting
    the **Sequences** page's Run button follows.
    """
    return AppSettings.load().guarded_operations_enabled


def _require_master_enable() -> None:
    """Refuse a guarded sequence run while the master enable is off.

    The headless twin of the page's gate: a real run needs the setting **in
    addition to** ``--confirm``. A refused run sends nothing and names the
    setting that owns it. A dry run never reaches this function.
    """
    if _master_enabled():
        return
    raise CliError(
        "Running a sequence sends the writes and method calls its document names, which is a "
        "guarded operation: turn on Settings → 'Allow guarded operations' "
        "(guarded_operations_enabled) to allow it, or use --dry-run; nothing was sent."
    )


def parse_inputs(values: list[str]) -> dict[str, str]:
    """``--input NAME=VALUE`` pairs; a missing name or ``=`` is a usage error."""
    inputs: dict[str, str] = {}
    for item in values:
        name, separator, value = item.partition("=")
        if not separator or not name.strip():
            raise CliError(f"--input expects NAME=VALUE, got {item!r}")
        inputs[name.strip()] = value
    return inputs


def _step_printer(quiet: bool):
    if quiet:
        return None

    def report(result: SequenceStepResult) -> None:
        line = f"  {result.status:<16} {result.phase:<12} {result.step_id:<24} {result.detail}"
        print(line.rstrip(), file=sys.stderr)

    return report


def _print_run(run: SequenceRun, *, quiet: bool) -> None:
    if not quiet:
        print()
        print(f"Gate: {run.gate_state or 'not involved'}")
    print(run.summary_text())
    if run.dry_run:
        print("Dry run: nothing was sent.")


async def run(args: argparse.Namespace) -> int:
    try:
        sequence = load_sequence_file(args.sequence)
    except SequenceDocumentError as exc:
        raise CliError(str(exc)) from exc
    inputs = parse_inputs(args.input)
    # The gate comes before the connection: an unguarded real run never opens one.
    if not args.dry_run:
        if not args.confirm:
            raise CliError(
                f"Running {sequence.name!r} sends its writes and method calls; repeat the command "
                "with --confirm to allow it, or use --dry-run. Nothing was sent."
            )
        _require_master_enable()
    settings = settings_from_args(args)

    trust_store = TrustStore(args.trust_store) if args.trust_store else TrustStore()
    service = OpcUaService(trust_store=trust_store)
    progress = ProgressPrinter(sys.stderr, quiet=args.quiet)
    try:
        if settings.is_secure:
            await approve_server_certificate(service, settings, args, trust_store, progress)
        await service.connect(settings)
        progress.note(
            f"Connected to {service.endpoint_url} (session {settings.auth_mode}, policy {args.policy or 'None'})"
        )
        run_result = await service.run_sequence(
            sequence,
            inputs=inputs,
            dry_run=args.dry_run,
            on_step=_step_printer(args.quiet),
        )
    finally:
        await service.shutdown()

    if args.json:
        with open(args.json, "w", encoding="utf-8") as stream:
            json.dump(run_result.to_dict(), stream, indent=2)
            stream.write("\n")
        if not args.quiet:
            print(f"JSON: {args.json}")

    _print_run(run_result, quiet=args.quiet)
    return EXIT_OK if run_result.status == STATUS_PASSED else EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected errors."""
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_logging(args)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except OpcUaWorkbenchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
