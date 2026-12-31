"""``opcua-wb-monitor``: one live data-change subscription, headless.

It is the headless twin of the **Live monitor** page: one user-started subscription over
the listed nodes through ``WorkbenchService.start_monitor`` (never a polling loop, never
a retry, never a write). Each notification is printed as it arrives, at the time this
client received it; the subscription is always removed again, including after a
cancellation.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from . import cli, defaults
from .errors import ConnectionFailedError, WorkbenchError
from .models import MonitorConfig, MonitorSample, isoformat
from .opcua.service import WorkbenchService

#: Default run length: a live subscription runs for a bounded time unless told otherwise.
DEFAULT_DURATION_S = 10.0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-monitor",
        description=(
            "Connect once, subscribe to data changes of the listed nodes and print each "
            "notification as it arrives."
        ),
        epilog=(
            "The subscription runs until --duration elapses, --count samples arrived, or you "
            "interrupt it; it is removed again in every case. A node the server refuses is "
            "named; when no node was accepted the command exits 1. Nothing is written, polled "
            "or retried.\n"
            "Exit codes: 0 the subscription ran, 1 the server accepted no node, 2 the input or "
            "the connection was refused, 130 interrupted."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("monitor")
    target.add_argument(
        "--node",
        action="append",
        required=True,
        metavar="NODEID",
        help="node to monitor; repeat for several",
    )
    target.add_argument(
        "--duration",
        type=float,
        default=DEFAULT_DURATION_S,
        metavar="S",
        help=f"stop after this many seconds (default: {DEFAULT_DURATION_S:g}; 0 = until --count or Ctrl+C)",
    )
    target.add_argument(
        "--count", type=int, metavar="N", help="stop after this many samples arrived"
    )
    target.add_argument(
        "--publishing-ms",
        type=float,
        default=defaults.DEFAULT_PUBLISHING_INTERVAL_MS,
        metavar="MS",
        help=f"publishing interval (default: {defaults.DEFAULT_PUBLISHING_INTERVAL_MS:g})",
    )
    target.add_argument(
        "--sampling-ms",
        type=float,
        default=defaults.DEFAULT_SAMPLING_INTERVAL_MS,
        metavar="MS",
        help=f"sampling interval (default: {defaults.DEFAULT_SAMPLING_INTERVAL_MS:g})",
    )
    target.add_argument(
        "--json", action="store_true", help="print one JSON object per sample on stdout"
    )
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def config_from_args(args: argparse.Namespace) -> MonitorConfig:
    return MonitorConfig(
        publishing_interval_ms=float(args.publishing_ms),
        sampling_interval_ms=float(args.sampling_ms),
    ).normalised()


def sample_document(sample: MonitorSample) -> dict[str, object]:
    """One notification as a JSON object; nothing is inferred from the server's value."""
    return {
        "node_id": sample.node_id,
        "value": sample.value_text,
        "status": sample.status,
        "source_timestamp": isoformat(sample.source_timestamp),
        "server_timestamp": isoformat(sample.server_timestamp),
        "received_at": isoformat(sample.received_at),
    }


async def wait_for_stop(done: asyncio.Event, duration: float) -> str:
    """Block until ``done`` is set or ``duration`` elapses (0 = no time limit)."""
    if duration <= 0:
        await done.wait()
        return "count"
    try:
        await asyncio.wait_for(done.wait(), timeout=duration)
    except TimeoutError:
        return "duration"
    return "count"


async def run(args: argparse.Namespace) -> int:
    node_ids = [str(item).strip() for item in args.node if str(item).strip()]
    if not node_ids:
        raise cli.CliError("Name at least one --node to monitor.")
    limit = int(args.count) if args.count is not None else 0
    if args.count is not None and limit < 1:
        raise cli.CliError("--count must be at least 1.")
    config = config_from_args(args)
    done = asyncio.Event()
    received = 0

    async def work(service: WorkbenchService) -> int:
        nonlocal received

        def emit(sample: MonitorSample) -> None:
            nonlocal received
            received += 1
            if args.json:
                print(json.dumps(sample_document(sample), ensure_ascii=False), flush=True)
            else:
                print(sample.line(), flush=True)
            if limit and received >= limit:
                done.set()

        try:
            items = await service.start_monitor(node_ids, config, emit)
        except WorkbenchError:
            raise
        except Exception as exc:
            raise ConnectionFailedError(
                f"The subscription could not be opened: {exc}"
            ) from exc
        for item in items:
            if not item.ok:
                print(f"refused: {item.label()}", file=sys.stderr)
        if not any(item.ok for item in items):
            print("The server accepted no node for this subscription.", file=sys.stderr)
            return cli.EXIT_FAILED
        stopped = "interrupted"
        try:
            stopped = await wait_for_stop(done, float(args.duration))
        finally:
            await service.stop_monitor()
        if not args.quiet:
            print(
                f"{received} sample(s); stopped by {stopped}; {config.describe()}.",
                file=sys.stderr,
            )
        return cli.EXIT_OK

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
