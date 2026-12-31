"""``opcua-wb-sequence``: dry-run or run one sequence document.

It is the headless twin of the **Sequences** page: the same ``sequence_document`` parser
and the same device-neutral runner. ``--dry-run`` describes the document without a
session and sends nothing; a real run needs both ``--confirm`` and the machine-local
master enable (off by default), takes the gate first, sends every write and call once
through the one write path and releases the gate in a ``finally``.
"""

from __future__ import annotations

import argparse

from . import cli
from .errors import SequenceError
from .opcua.service import WorkbenchService
from .sequence_document import SequenceDocument, load_sequence


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-sequence",
        description=(
            "Describe a sequence document without a session (--dry-run), or run it once against "
            "one endpoint behind --confirm and the guarded-operations master enable."
        ),
        epilog=(
            "A dry run needs no --endpoint, connects to nothing and sends nothing.\n"
            "A real run needs both --confirm and the application setting \"Allow guarded "
            "operations\" enabled (off by default). The gate is taken first and released in a "
            "finally block, every write and call is sent once, and a failed step aborts the run "
            "with nothing rolled back and nothing retried.\n"
            "Exit codes: 0 the dry run or the run passed, 1 a step failed or the server refused, "
            "2 the input or the guard refused before anything was sent."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("sequence")
    target.add_argument("--document", required=True, metavar="FILE", help="sequence document (.json)")
    target.add_argument(
        "--input",
        action="append",
        metavar="NAME=VALUE",
        default=[],
        help="override one declared ${name} input; repeat for several",
    )
    target.add_argument(
        "--dry-run", action="store_true", help="describe what the document would do and send nothing"
    )
    target.add_argument("--json", action="store_true", help="print a JSON document on stdout")
    cli.add_guard_argument(parser)
    cli.add_connection_arguments(parser, required=False)
    cli.add_output_arguments(parser)
    return parser


def inputs_from_args(args: argparse.Namespace) -> dict[str, str]:
    """``--input NAME=VALUE`` flags as a mapping; a malformed one is refused by name."""
    values: dict[str, str] = {}
    for item in args.input:
        name, separator, value = str(item).partition("=")
        if not separator or not name.strip():
            raise cli.CliError(f"--input {item!r} is not NAME=VALUE.")
        values[name.strip()] = value
    return values


def load_document(path_text: str) -> SequenceDocument:
    try:
        document = load_sequence(path_text)
    except SequenceError as exc:
        raise cli.CliError(str(exc)) from exc
    return document


def _dry_run(args: argparse.Namespace, document: SequenceDocument, values: dict[str, str]) -> int:
    try:
        document.resolve(values)
        lines = document.dry_run(values)
    except SequenceError as exc:
        raise cli.CliError(str(exc)) from exc
    if args.json:
        cli.print_json(
            cli.summary_document(
                "sequence", mode="dry-run", name=document.name, lines=lines, sent=False
            )
        )
    else:
        print("\n".join(lines))
    return cli.EXIT_OK


async def run(args: argparse.Namespace) -> int:
    values = inputs_from_args(args)
    document = load_document(args.document)
    if args.dry_run:
        return _dry_run(args, document, values)
    if not str(args.endpoint or "").strip():
        raise cli.CliError("--endpoint is required to run a sequence; --dry-run needs none.")
    try:
        document.resolve(values)
    except SequenceError as exc:
        raise cli.CliError(str(exc)) from exc
    authority = cli.require_guard(args)

    async def work(service: WorkbenchService) -> int:
        try:
            outcome = await service.run_sequence(document, values=values, authorization=authority)
        except SequenceError as exc:
            raise cli.CliError(str(exc)) from exc
        if args.json:
            cli.print_json(
                cli.summary_document(
                    "sequence",
                    mode="run",
                    name=outcome.name,
                    ok=outcome.ok,
                    sent=True,
                    gate_acquired=outcome.gate_acquired,
                    gate_released=outcome.gate_released,
                    gate_problem=outcome.gate_problem,
                    steps=[
                        {
                            "step_id": report.step_id,
                            "kind": report.kind,
                            "status": report.status,
                            "detail": report.detail,
                        }
                        for report in outcome.reports
                    ],
                    notes=list(outcome.notes),
                    describe=outcome.describe(),
                )
            )
        else:
            print(outcome.describe())
            print("\n".join(outcome.lines()))
        return cli.EXIT_OK if outcome.ok else cli.EXIT_FAILED

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
