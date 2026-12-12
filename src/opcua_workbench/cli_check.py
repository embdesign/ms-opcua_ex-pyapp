"""Headless functional checks: the ``opcua-wb-check`` command.

Runs the same bounded suite as the **Tests** tab through the same
:class:`~opcua_workbench.opcua.client_service.OpcUaService` call
(`run_functional_tests`), so a service engineer and a CI job get the same verdict
and the same report files.

The suite is read-only: discovery, browsing, attribute and value reads,
subscriptions, latency and (opt-in) connection recovery. It never writes a value
and never calls a method; the guarded write/method-call checks arrive with the
write phase. The only disruptive read-only check (connection interruption) stays
opt-in through ``--include-recovery``.

Exit codes: ``0`` no check failed, ``1`` connection/session failure, ``2``
unusable arguments/configuration, ``3`` at least one check failed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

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
from .config import TrustStore
from .defaults import (
    DEFAULT_LATENCY_SAMPLES,
    DEFAULT_NOTIFICATION_WAIT_SECONDS,
    DEFAULT_PUBLISHING_INTERVAL_MS,
    DEFAULT_SAMPLING_INTERVAL_MS,
)
from .errors import OpcUaWorkbenchError
from .models import STATUS_FAILED, TestConfig, TestProgress, TestRun
from .opcua.client_service import OpcUaService
from .opcua.node_ids import normalise_node_id

# The suite is the Tests tab's, so its JSON output is that report's canonical document.
from .reporting import run_to_document, write_html_report, write_json_report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-check",
        description=(
            "Run the bounded functional and interoperability checks against one OPC UA server and "
            "print or write the report."
        ),
        epilog=(
            "Examples:\n"
            "  opcua-wb-check --endpoint opc.tcp://192.168.1.100:4840\n"
            "  opcua-wb-check --endpoint opc.tcp://plc:4840 --variable ns=2;s=Temperature --json\n"
            "  opcua-wb-check --endpoint opc.tcp://plc:4840 --report checks.html --quiet\n"
            "\n"
            "The checks are read-only: nothing is written and no method is called. Passwords are read "
            "from --password-env or prompted on a terminal; they are never accepted as command-line arguments."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    target = parser.add_argument_group("target")
    target.add_argument("--endpoint", required=True, help="OPC UA endpoint URL, e.g. opc.tcp://192.168.1.100:4840")
    target.add_argument("--root", default="i=85", metavar="NODEID", help="browse root for the checks (default: i=85)")
    target.add_argument(
        "--variable",
        metavar="NODEID",
        help="variable the value, subscription and latency checks use (default: auto-detected near the root)",
    )

    timing = parser.add_argument_group("timing")
    timing.add_argument(
        "--publishing-interval",
        type=float,
        default=DEFAULT_PUBLISHING_INTERVAL_MS,
        metavar="MS",
        help=f"requested publishing interval in ms (default: {DEFAULT_PUBLISHING_INTERVAL_MS:.0f})",
    )
    timing.add_argument(
        "--sampling-interval",
        type=float,
        default=DEFAULT_SAMPLING_INTERVAL_MS,
        metavar="MS",
        help=f"requested sampling interval in ms (default: {DEFAULT_SAMPLING_INTERVAL_MS:.0f})",
    )
    timing.add_argument(
        "--notification-wait",
        type=float,
        default=DEFAULT_NOTIFICATION_WAIT_SECONDS,
        metavar="SECONDS",
        help=f"how long the subscription check waits for a notification (default: {DEFAULT_NOTIFICATION_WAIT_SECONDS:g})",
    )
    timing.add_argument(
        "--latency-samples",
        type=int,
        default=DEFAULT_LATENCY_SAMPLES,
        metavar="N",
        help=f"read samples for the latency check (default: {DEFAULT_LATENCY_SAMPLES})",
    )
    timing.add_argument(
        "--include-recovery",
        action="store_true",
        help="also run the opt-in check that closes the secure channel and reconnects (interrupts subscriptions)",
    )

    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="print the run as one versioned JSON document")
    output.add_argument(
        "--report",
        metavar="PATH",
        help="write a report: .json or .html (the same writers the Tests tab uses)",
    )

    add_connection_arguments(parser)
    add_output_arguments(parser)
    return parser


def _config_from_args(args: argparse.Namespace) -> TestConfig:
    """Build the read-only suite configuration.

    The guarded write/method-call options arrive with the write phase; this
    command never sets ``allow_writes`` and never fills targets.
    """
    return TestConfig(
        root_node_id=normalise_node_id(args.root),
        variable_node_id=normalise_node_id(args.variable) if args.variable else None,
        publishing_interval_ms=float(args.publishing_interval),
        sampling_interval_ms=float(args.sampling_interval),
        notification_wait_seconds=float(args.notification_wait),
        latency_samples=int(args.latency_samples),
        include_channel_recovery=bool(args.include_recovery),
    ).normalised()


def _print_run(run: TestRun, *, as_json: bool) -> None:
    if as_json:
        # The canonical run document, so the CLI and the Tests tab's JSON report agree.
        print(json.dumps(run_to_document(run), indent=2, ensure_ascii=False, default=str))
        return
    print(run.summary_text())
    for check in run.checks:
        marker = {"passed": "ok  ", "failed": "FAIL", "skipped": "skip"}.get(check.status, check.status)
        detail = f" — {check.detail}" if check.detail else ""
        print(f"  {marker}  {check.id:<28} {check.name}{detail}")


def _write_report(run: TestRun, path: str) -> None:
    target = path.lower()
    if target.endswith(".json"):
        result = write_json_report(run, path)
    elif target.endswith((".html", ".htm")):
        result = write_html_report(run, path)
    else:
        raise CliError("--report needs a .json or .html path.")
    print(f"report: {result.path} ({result.bytes_written} bytes)", file=sys.stderr)


async def _run(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    settings = settings_from_args(args)
    trust_store = TrustStore(args.trust_store) if args.trust_store else TrustStore()
    service = OpcUaService(trust_store=trust_store)
    progress = ProgressPrinter(sys.stderr, quiet=args.quiet)

    def report_progress(update: TestProgress) -> None:
        prefix = f"{update.current}/{update.total}".strip() if update.total else update.phase
        progress.note(f"{prefix} {update.message}".strip())

    if settings.is_secure:
        await approve_server_certificate(service, settings, args, trust_store, progress)
    await service.connect(settings)
    try:
        run = await service.run_functional_tests(config, progress=report_progress)
    finally:
        await service.shutdown()

    _print_run(run, as_json=args.json)
    if args.report:
        _write_report(run, args.report)
    failed = [check for check in run.checks if check.status == STATUS_FAILED]
    progress.note(f"{len(run.checks)} check(s), {len(failed)} failed")
    return EXIT_INVALID_OUTPUT if failed else EXIT_OK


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
