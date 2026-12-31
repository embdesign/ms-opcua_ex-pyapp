"""``opcua-wb-conditions``: read the state of condition nodes on demand, headless.

It is the headless twin of the Condition state page: one call to
``WorkbenchService.read_condition_states`` per listed node, which browses the standard
``AckedState``/``ConfirmedState``/``EnabledState``/``Retain`` components and reads them
once. State is **read, never tracked**: no event is interpreted, nothing is cached,
nothing is subscribed and nothing is written. A component the node does not expose is
printed as *not exposed*, never as ``false``.
"""

from __future__ import annotations

import argparse

from . import cli
from .models import ConditionState
from .opcua.service import WorkbenchService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-conditions",
        description=(
            "Connect once and read the standard condition state components of each listed node, "
            "once per request."
        ),
        epilog=(
            "The state is read on demand, never inferred from an event and never tracked. A "
            "component the node does not expose is printed as 'not exposed', never as false.\n"
            "Exit codes: 0 every listed node exposed at least one condition component, 1 a node "
            "exposed none (it is not a condition this client can read) or the server refused, 2 "
            "the input or the connection was refused."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("conditions")
    target.add_argument(
        "--node",
        action="append",
        required=True,
        metavar="NODEID",
        help="condition node to read; repeat for several",
    )
    target.add_argument(
        "--json", action="store_true", help="print the condition states as a JSON document"
    )
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def state_document(state: ConditionState) -> dict[str, object]:
    """One condition state as JSON; ``null`` means *the node does not expose it*."""
    return {
        "node_id": state.node_id,
        "browse_name": state.browse_name,
        "acked": state.acked,
        "confirmed": state.confirmed,
        "enabled": state.enabled,
        "retain": state.retain,
        "exposes_any_state": state.exposes_any_state(),
        "problems": list(state.problems),
        "line": state.line(),
    }


def state_lines(state: ConditionState) -> list[str]:
    lines = [state.line()]
    if not state.exposes_any_state():
        lines.append("  no standard condition component was exposed by this node")
    lines.extend(f"  problem: {problem}" for problem in state.problems)
    return lines


async def run(args: argparse.Namespace) -> int:
    node_ids = [str(item).strip() for item in args.node if str(item).strip()]
    if not node_ids:
        raise cli.CliError("Name at least one --node to read.")

    async def work(service: WorkbenchService) -> int:
        states = await service.read_condition_states(node_ids)
        # A component a condition does not expose is an honest absence, not a failure; a node
        # that exposes nothing at all is not a condition this client can read.
        failed = any(not state.exposes_any_state() for state in states)
        if args.json:
            cli.print_json(
                cli.summary_document(
                    "conditions", states=[state_document(state) for state in states]
                )
            )
        else:
            for state in states:
                print("\n".join(state_lines(state)))
        return cli.EXIT_FAILED if failed else cli.EXIT_OK

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
