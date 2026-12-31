"""``opcua-wb-events``: one live event subscription, headless.

It is the headless twin of the **Events** page's subscription: one user-started event
subscription on a notifier node through ``WorkbenchService.start_events``. Each
notification is printed as the fields the server actually filled in; a field the server
left empty is reported as *not stated*, never invented. The subscription is always
removed again, including after a cancellation. Nothing is written and nothing is
acknowledged.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from . import cli, defaults
from .errors import ConnectionFailedError, WorkbenchError
from .models import EventConfig, EventRecord, isoformat
from .opcua.service import WorkbenchService

#: Default run length: a live subscription runs for a bounded time unless told otherwise.
DEFAULT_DURATION_S = 10.0

#: Default event source: the standard Server object, which is where the demo emits events.
DEFAULT_SOURCE = "i=2253"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-events",
        description=(
            "Connect once, subscribe to events of a notifier node and print each event as it "
            "arrives."
        ),
        epilog=(
            "The subscription runs until --duration elapses, --count events arrived, or you "
            "interrupt it; it is removed again in every case. A node that is not an event "
            "notifier is refused by the server and named. A field the server left empty is "
            "printed as 'not stated'. Nothing is acknowledged, written or retried.\n"
            "Exit codes: 0 the subscription ran, 1 the server refused the subscription, 2 the "
            "input or the connection was refused, 130 interrupted."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("events")
    target.add_argument(
        "--source",
        default=DEFAULT_SOURCE,
        metavar="NODEID",
        help=f"notifier node to subscribe to (default: {DEFAULT_SOURCE}, the Server object)",
    )
    target.add_argument(
        "--duration",
        type=float,
        default=DEFAULT_DURATION_S,
        metavar="S",
        help=f"stop after this many seconds (default: {DEFAULT_DURATION_S:g}; 0 = until --count or Ctrl+C)",
    )
    target.add_argument(
        "--count", type=int, metavar="N", help="stop after this many events arrived"
    )
    target.add_argument(
        "--publishing-ms",
        type=float,
        default=defaults.DEFAULT_PUBLISHING_INTERVAL_MS,
        metavar="MS",
        help=f"publishing interval (default: {defaults.DEFAULT_PUBLISHING_INTERVAL_MS:g})",
    )
    target.add_argument(
        "--queue-size",
        type=int,
        default=defaults.DEFAULT_EVENT_QUEUE_SIZE,
        metavar="N",
        help=f"server-side queue depth (default: {defaults.DEFAULT_EVENT_QUEUE_SIZE})",
    )
    target.add_argument(
        "--json", action="store_true", help="print one JSON object per event on stdout"
    )
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def config_from_args(args: argparse.Namespace) -> EventConfig:
    return EventConfig(
        publishing_interval_ms=float(args.publishing_ms),
        queue_size=int(args.queue_size),
    ).normalised()


def event_document(record: EventRecord) -> dict[str, object]:
    """One event as a JSON object: the standard fields plus every selected field."""
    return {
        "event_type": record.event_type,
        "source_name": record.source_name,
        "source_node": record.source_node,
        "message": record.message,
        "severity": record.severity,
        "time": isoformat(record.event_time),
        "received_at": isoformat(record.received_at),
        "fields": {name: value for name, value in record.fields},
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
    source = str(args.source or "").strip()
    if not source:
        raise cli.CliError("Name the --source notifier node to subscribe to.")
    limit = int(args.count) if args.count is not None else 0
    if args.count is not None and limit < 1:
        raise cli.CliError("--count must be at least 1.")
    config = config_from_args(args)
    done = asyncio.Event()
    received = 0

    async def work(service: WorkbenchService) -> int:
        nonlocal received

        def emit(record: EventRecord) -> None:
            nonlocal received
            received += 1
            if args.json:
                print(json.dumps(event_document(record), ensure_ascii=False), flush=True)
            else:
                print(record.line(), flush=True)
            if limit and received >= limit:
                done.set()

        try:
            await service.start_events(source, config, emit)
        except WorkbenchError:
            raise
        except Exception as exc:
            raise ConnectionFailedError(
                f"The event subscription on {source} was refused: {exc}"
            ) from exc
        stopped = "interrupted"
        try:
            stopped = await wait_for_stop(done, float(args.duration))
        finally:
            await service.stop_events()
        if not args.quiet:
            print(
                f"{received} event(s) from {source}; stopped by {stopped}; {config.describe()}.",
                file=sys.stderr,
            )
        return cli.EXIT_OK

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
