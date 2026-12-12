"""Headless events: the ``opcua-wb-events`` command.

Creates one event subscription through the same
:class:`~opcua_workbench.opcua.client_service.OpcUaService` the Events tab uses,
prints every event until ``--count`` is reached or ``--seconds`` elapse, and
stops. ``--history`` reads one source's stored events instead (one bounded
``ReadEventDetails``, no subscription). It is the headless twin of that page:

* ``--refresh`` asks the server once to re-publish the conditions it already
  retains (``ConditionRefresh``) and reports whether ``RefreshStart``/
  ``RefreshEnd`` arrived.

The guarded condition method calls (``Acknowledge`` and friends) arrive with
Phase 5 together with the write path; this command never sends one.

Exit codes: ``0`` at least one event was received, ``1`` connection or
subscription failure, ``2`` unusable arguments/configuration, ``3`` the run ended
without any event.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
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
    parse_iso_time,
    settings_from_args,
)
from .config import TrustStore
from .defaults import (
    DEFAULT_EVENT_PUBLISHING_INTERVAL_MS,
    DEFAULT_HISTORY_MAX_VALUES,
    MAX_HISTORY_MAX_VALUES,
)
from .errors import OpcUaWorkbenchError
from .exporters.observation_log import write_observation_log
from .models import (
    STATUS_PASSED,
    ConditionRefreshResult,
    EventConfig,
    EventHistoryConfig,
    EventNotification,
)
from .opcua.client_service import OpcUaService
from .opcua.event_service import SERVER_OBJECT_NODE_ID
from .opcua.node_ids import normalise_node_id

HISTORY_FORMAT = "opcua-wb-event-history"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-events",
        description="Subscribe to the events of one or more OPC UA event sources and print them.",
        epilog=(
            "Examples:\n"
            "  opcua-wb-events --endpoint opc.tcp://192.168.1.100:4840 --seconds 30\n"
            "  opcua-wb-events --endpoint opc.tcp://plc:4840 --event-type i=2782 --select Severity "
            "--min-severity 500 --refresh --json\n"
            "  opcua-wb-events --endpoint opc.tcp://plc:4840 --history "
            "--from 2026-11-21T00:00:00Z --to 2026-11-21T12:00:00Z --json\n"
            "\n"
            "Passwords are read from --password-env or prompted on a terminal; they are never "
            "accepted as command-line arguments."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    target = parser.add_argument_group("target")
    target.add_argument("--endpoint", required=True, help="OPC UA endpoint URL, e.g. opc.tcp://192.168.1.100:4840")
    target.add_argument(
        "--source",
        action="append",
        metavar="NODEID",
        help=f"event source NodeId; repeat for several sources (default: the Server object {SERVER_OBJECT_NODE_ID})",
    )
    target.add_argument(
        "--event-type",
        metavar="NODEID",
        default="",
        help="event type whose fields are requested (default: BaseEventType, i.e. every event)",
    )

    parser.add_argument(
        "--publishing-interval",
        type=float,
        default=DEFAULT_EVENT_PUBLISHING_INTERVAL_MS,
        metavar="MS",
        help=f"requested publishing interval in ms (default: {DEFAULT_EVENT_PUBLISHING_INTERVAL_MS:.0f})",
    )
    parser.add_argument("--queue-size", type=int, default=0, metavar="N", help="server queue size per item (0 = default)")
    parser.add_argument(
        "--select",
        action="append",
        metavar="NAME",
        help="extra EventType property to request, e.g. ConditionClassId or 2:Temperature; repeatable",
    )
    parser.add_argument(
        "--min-severity",
        type=int,
        default=None,
        metavar="N",
        help="server-side filter: only events with at least this Severity",
    )
    parser.add_argument("--seconds", type=float, default=10.0, help="run duration in seconds (default: 10)")
    parser.add_argument(
        "--count",
        type=int,
        default=0,
        metavar="N",
        help="stop after N events; 0 = run for --seconds (default: 0)",
    )
    parser.add_argument("--json", action="store_true", help="print one JSON object per event")
    parser.add_argument(
        "--output",
        metavar="FILE",
        help="also write the received events to FILE when the run ends (.csv or versioned JSON)",
    )

    history = parser.add_argument_group("stored events")
    history.add_argument(
        "--history",
        action="store_true",
        help="read the stored events of one source (ReadEventDetails) instead of subscribing",
    )
    history.add_argument("--from", dest="start", metavar="ISO", help="start of the stored-event range")
    history.add_argument("--to", dest="end", metavar="ISO", help="end of the stored-event range")
    history.add_argument(
        "--max-events",
        type=int,
        default=DEFAULT_HISTORY_MAX_VALUES,
        metavar="N",
        help=f"hard cap on stored events, at most {MAX_HISTORY_MAX_VALUES} (default: {DEFAULT_HISTORY_MAX_VALUES})",
    )

    condition = parser.add_argument_group("condition refresh")
    condition.add_argument(
        "--refresh",
        action="store_true",
        help="send one ConditionRefresh after the subscription starts and report its refresh events",
    )

    add_connection_arguments(parser)
    add_output_arguments(parser)
    return parser


def _event_line(notification: EventNotification) -> str:
    severity = "" if notification.severity is None else str(notification.severity)
    source = notification.source_name or notification.source_node
    return (
        f"{notification.time or notification.received_at.isoformat()}  {severity:>5}  "
        f"{notification.event_type}  {source}  {notification.message}"
    ).rstrip()


def _print_refresh(result: ConditionRefreshResult, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps({"condition_refresh": result.to_dict()}, ensure_ascii=False, default=str), flush=True)
        return
    print(f"condition-refresh: {result.summary_text()}", file=sys.stderr, flush=True)


def _check_history_mode(args: argparse.Namespace) -> None:
    """Validate ``--history`` and its exclusive options before connecting."""
    if not args.history:
        if args.start or args.end or args.max_events != DEFAULT_HISTORY_MAX_VALUES:
            raise CliError("--from, --to and --max-events only apply together with --history.")
        return
    if args.refresh:
        raise CliError("--history reads stored events; it cannot also refresh conditions.")
    if args.count:
        raise CliError("--count applies to a live subscription; use --max-events with --history.")
    if len(args.source or [SERVER_OBJECT_NODE_ID]) != 1:
        raise CliError("Stored-event reads target one source; pass exactly one --source.")
    if args.start and args.end:
        start = parse_iso_time(args.start, "--from")
        end = parse_iso_time(args.end, "--to")
        if start and end and start > end:
            raise CliError("--from must not be after --to.")


async def _run(args: argparse.Namespace) -> int:
    _check_history_mode(args)
    if args.history:
        return await _run_history(args)
    settings = settings_from_args(args)
    trust_store = TrustStore(args.trust_store) if args.trust_store else TrustStore()
    service = OpcUaService(trust_store=trust_store)
    progress = ProgressPrinter(sys.stderr, quiet=args.quiet)
    sources = [normalise_node_id(source) for source in (args.source or [SERVER_OBJECT_NODE_ID])]
    config = EventConfig(
        publishing_interval_ms=float(args.publishing_interval),
        queue_size=int(args.queue_size),
        event_type_node_id=str(args.event_type or ""),
        select_fields=[str(text) for text in (args.select or [])],
        min_severity=None if args.min_severity is None else int(args.min_severity),
    ).normalised()

    received = 0
    collected: list[EventNotification] = []
    refresh_result: ConditionRefreshResult | None = None

    def emit(payload: Any) -> None:
        nonlocal received
        if not isinstance(payload, EventNotification):
            detail = getattr(payload, "detail", "")
            print(f"subscription: {payload.status} {detail}".rstrip(), file=sys.stderr, flush=True)
            return
        received += 1
        collected.append(payload)
        if args.json:
            print(json.dumps(payload.to_dict(), ensure_ascii=False, default=str), flush=True)
        else:
            print(_event_line(payload), flush=True)

    try:
        if settings.is_secure:
            await approve_server_certificate(service, settings, args, trust_store, progress)
        await service.connect(settings)
        start = await service.start_event_monitor(sources, config, emit=emit)
        accepted = sum(1 for info in start.sources if info.ok)
        progress.note(f"Event subscription {start.subscription_id}: {accepted} of {len(start.sources)} source(s) active")
        for info in start.sources:
            if not info.ok:
                progress.note(f"{info.node_id} was rejected: {info.status} {info.detail}".rstrip())
        if accepted == 0:
            return EXIT_FAILED

        if args.refresh:
            refresh_result = await service.refresh_event_conditions(reference="opcua-wb-events --refresh")
            _print_refresh(refresh_result, as_json=args.json)

        deadline = time.monotonic() + max(0.0, float(args.seconds))
        while time.monotonic() < deadline:
            if args.count > 0 and received >= args.count:
                break
            await asyncio.sleep(0.05)
    finally:
        try:
            await service.event_monitor_stop()
        finally:
            await service.shutdown()

    progress.note(f"Received {received} event(s)")
    if args.output:
        written = write_observation_log(
            args.output,
            kind="events",
            payloads=collected,
            endpoint_url=settings.endpoint_url,
        )
        progress.note(f"{len(collected)} event(s) written to {written}")
    # A run that asked for a refresh is judged by that call as well: the events
    # themselves are the subscription's own output and may legitimately be empty
    # (a server publishes on its own interval).
    if refresh_result is not None:
        return EXIT_OK if refresh_result.status == STATUS_PASSED else EXIT_INVALID_OUTPUT
    return EXIT_OK if received > 0 else EXIT_INVALID_OUTPUT


async def _run_history(args: argparse.Namespace) -> int:
    """Read one source's stored events; no subscription and no write."""
    settings = settings_from_args(args)
    trust_store = TrustStore(args.trust_store) if args.trust_store else TrustStore()
    service = OpcUaService(trust_store=trust_store)
    progress = ProgressPrinter(sys.stderr, quiet=args.quiet)
    source = normalise_node_id((args.source or [SERVER_OBJECT_NODE_ID])[0])
    config = EventHistoryConfig(
        start=parse_iso_time(args.start, "--from"),
        end=parse_iso_time(args.end, "--to"),
        max_values=int(args.max_events),
        event_type_node_id=str(args.event_type or ""),
        select_fields=[str(text) for text in (args.select or [])],
        min_severity=None if args.min_severity is None else int(args.min_severity),
    ).normalised()
    try:
        if settings.is_secure:
            await approve_server_certificate(service, settings, args, trust_store, progress)
        await service.connect(settings)
        result = await service.read_event_history(source, config)
    finally:
        await service.shutdown()

    if args.json:
        print(
            json.dumps(
                {"format": HISTORY_FORMAT, "version": 1, "result": result.to_dict()},
                indent=2,
                ensure_ascii=False,
                default=str,
            )
        )
    else:
        print(result.summary_text())
        for notification in result.events:
            print(_event_line(notification))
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
