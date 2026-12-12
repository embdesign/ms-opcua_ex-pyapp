"""Headless history: the ``opcua-wb-history`` command.

Reads one variable's raw/processed history through the same service the History
tab uses (one bounded ``HistoryRead``, continuation points released).
Output is text, a versioned JSON document or CSV rows.

Exit codes: ``0`` a Good HistoryRead, ``1`` connection/session failure, ``2``
unusable arguments/configuration, ``3`` a Bad HistoryRead status.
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
from .cli import (
    parse_iso_time as _parse_time,
)
from .config import TrustStore
from .defaults import DEFAULT_HISTORY_MAX_VALUES, MAX_HISTORY_MAX_VALUES
from .errors import OpcUaWorkbenchError
from .exporters.history_log import history_log_csv, history_log_document
from .formatting import flatten_for_csv
from .models import (
    HISTORY_AGGREGATES,
    HistoryConfig,
    HistoryResult,
)
from .opcua.client_service import OpcUaService
from .opcua.node_ids import normalise_node_id
from .trend import build_trend_series, sparkline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-history",
        description="Read the raw history of one OPC UA variable and print it as text, JSON or CSV.",
        epilog=(
            "Examples:\n"
            "  opcua-wb-history --endpoint opc.tcp://192.168.1.100:4840 --node ns=2;s=Temperature\n"
            "  opcua-wb-history --endpoint opc.tcp://plc:4840 --node ns=2;s=Speed "
            "--from 2026-11-21T00:00:00Z --csv\n"
            "\n"
            "Passwords are read from --password-env or prompted on a terminal; they are never "
            "accepted as command-line arguments."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    target = parser.add_argument_group("target")
    target.add_argument("--endpoint", required=True, help="OPC UA endpoint URL, e.g. opc.tcp://192.168.1.100:4840")
    target.add_argument("--node", required=True, metavar="NODEID", help="NodeId of the historizing variable")
    target.add_argument("--from", dest="start", metavar="ISO", help="start of the range (default: open)")
    target.add_argument("--to", dest="end", metavar="ISO", help="end of the range (default: open)")
    target.add_argument(
        "--max-values",
        type=int,
        default=DEFAULT_HISTORY_MAX_VALUES,
        metavar="N",
        help=f"client-side value cap, at most {MAX_HISTORY_MAX_VALUES} (default: {DEFAULT_HISTORY_MAX_VALUES})",
    )
    target.add_argument(
        "--aggregate",
        choices=HISTORY_AGGREGATES,
        help="processed read (requires --from and --to); the server may not support it",
    )
    target.add_argument(
        "--interval",
        dest="processing_interval",
        type=float,
        default=0.0,
        metavar="MS",
        help="processing interval for an aggregate in ms (0 = one value over the range)",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="print a versioned JSON document")
    output.add_argument("--csv", action="store_true", help="print CSV rows (header included)")
    parser.add_argument(
        "--sparkline",
        action="store_true",
        help="also print the numeric values as a one-line text trend (text output only)",
    )

    add_connection_arguments(parser)
    add_output_arguments(parser)
    return parser


def _write_csv(result: HistoryResult) -> None:
    # The one CSV writer, shared with the History tab's *Export values…* button.
    sys.stdout.write(history_log_csv(result))


def _print_result(
    result: HistoryResult, *, as_json: bool, as_csv: bool, as_sparkline: bool = False
) -> None:
    if as_json:
        print(
            json.dumps(
                history_log_document(result),
                indent=2,
                ensure_ascii=False,
                default=str,
            )
        )
        return
    if as_csv:
        _write_csv(result)
        return
    print(result.summary_text())
    for snapshot in result.values:
        stamp = snapshot.source_timestamp or snapshot.server_timestamp or ""
        print(f"{stamp}  {snapshot.status}  {flatten_for_csv(snapshot.value)}")
    if as_sparkline:
        series = build_trend_series(result.values)
        trend = sparkline(series)
        if trend:
            print(f"trend  {trend}")
            print(f"       {series.summary_text()}")
        else:
            print("trend  no numeric values to plot")


async def _run(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    config = HistoryConfig(
        start=_parse_time(args.start, "--from"),
        end=_parse_time(args.end, "--to"),
        max_values=int(args.max_values),
        aggregate=args.aggregate,
        processing_interval_ms=float(args.processing_interval),
    ).normalised()
    trust_store = TrustStore(args.trust_store) if args.trust_store else TrustStore()
    service = OpcUaService(trust_store=trust_store)
    progress = ProgressPrinter(sys.stderr, quiet=args.quiet)
    try:
        if settings.is_secure:
            await approve_server_certificate(service, settings, args, trust_store, progress)
        await service.connect(settings)
        result = await service.read_history(normalise_node_id(args.node), config)
    finally:
        await service.shutdown()

    _print_result(result, as_json=args.json, as_csv=args.csv, as_sparkline=args.sparkline)
    return EXIT_OK if result.status == "Good" else EXIT_INVALID_OUTPUT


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
