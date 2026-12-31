"""``opcua-wb-history``: read raw history of one node, headless.

It is the headless twin of the **History** page's read: one call to
``WorkbenchService.read_history`` with a bounded ``NumValuesPerNode``. A refused window,
an empty answer and a continuation point are all reported the way the service reports
them — an empty window is *nothing in this request*, never "the node has no history", and
a continuation point is named rather than paged silently.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime

from . import cli, defaults
from .models import HistoryQuery, HistoryResult, default_history_query, isoformat
from .opcua.service import WorkbenchService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-history",
        description=(
            "Connect once and read the raw history of one node in one bounded request, with the "
            "status of every value."
        ),
        epilog=(
            "Without --start/--end the read asks for the last hour, up to now. A window the "
            "server refuses, an empty answer and a continuation point are reported as such: an "
            "empty answer is 'nothing in this request', never proof that the node has no "
            "history, and a continuation point is named rather than paged silently.\n"
            "Exit codes: 0 the read returned Good, 1 the server refused the read, 2 the input "
            "or the connection was refused."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("history")
    target.add_argument("--node", required=True, metavar="NODEID", help="node to read history of")
    target.add_argument(
        "--start", metavar="ISO", help="lower time bound, e.g. 2026-12-31T09:00:00Z (default: an hour ago)"
    )
    target.add_argument(
        "--end", metavar="ISO", help="upper time bound (default: now, when --start is not given)"
    )
    target.add_argument(
        "--num-values",
        type=int,
        default=defaults.DEFAULT_HISTORY_NUM_VALUES,
        metavar="N",
        help=f"values to request (default: {defaults.DEFAULT_HISTORY_NUM_VALUES})",
    )
    target.add_argument("--json", action="store_true", help="print the read as a JSON document")
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def parse_time(value: str | None, flag: str) -> datetime | None:
    """An ISO-8601 timestamp from a flag, or ``None`` when the flag was not given."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise cli.CliError(f"{flag} {text!r} is not an ISO-8601 timestamp.") from exc
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def query_from_args(args: argparse.Namespace) -> HistoryQuery:
    start = parse_time(args.start, "--start")
    end = parse_time(args.end, "--end")
    if start is None and end is None:
        base = default_history_query()
        return HistoryQuery(
            start=base.start, end=base.end, num_values=int(args.num_values)
        ).normalised()
    return HistoryQuery(start=start, end=end, num_values=int(args.num_values)).normalised()


def result_document(result: HistoryResult, query: HistoryQuery) -> dict[str, object]:
    return {
        "node_id": result.node_id,
        "status": result.status,
        "window": query.window_text(),
        "num_values": query.num_values,
        "count": result.count(),
        "good_count": result.good_count(),
        "continuation": result.continuation,
        "summary": result.summary(),
        "problems": list(result.problems),
        "samples": [
            {
                "value": sample.value_text,
                "status": sample.status,
                "source_timestamp": isoformat(sample.source_timestamp),
                "server_timestamp": isoformat(sample.server_timestamp),
            }
            for sample in result.samples
        ],
        "read_at": isoformat(result.read_at),
    }


def result_lines(result: HistoryResult, query: HistoryQuery) -> list[str]:
    lines = [f"{result.node_id}: {result.summary()}"]
    lines.append(f"  Window: {query.window_text()} ({query.describe()})")
    lines.extend(f"  {sample.line()}" for sample in result.samples)
    lines.extend(f"  problem: {problem}" for problem in result.problems)
    return lines


async def run(args: argparse.Namespace) -> int:
    query = query_from_args(args)
    node_id = str(args.node or "").strip()
    if not node_id:
        raise cli.CliError("Name one --node to read history of.")

    async def work(service: WorkbenchService) -> int:
        result = await service.read_history(node_id, query)
        if args.json:
            cli.print_json(
                cli.summary_document("history", result=result_document(result, query))
            )
        else:
            print("\n".join(result_lines(result, query)))
        return cli.EXIT_OK if result.status == "Good" else cli.EXIT_FAILED

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
