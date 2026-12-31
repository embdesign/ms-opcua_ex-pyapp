"""``opcua-wb-check``: run the fixed read-only checks, headless.

It is the headless twin of the **Checks…** dialog and the report writer: one call to
``WorkbenchService.run_checks`` (the same fixed, read-only list; a refused read is
*failed* with its StatusCode and a missing prerequisite is *skipped* with its reason) and
the same versioned report document from ``reporting.py``. Nothing is written and nothing
is retried.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from . import cli
from .models import CheckResult, CheckRun
from .opcua.service import WorkbenchService
from .reporting import report_document, report_html, report_json

REPORT_SUFFIXES: tuple[str, ...] = (".json", ".html")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-check",
        description=(
            "Connect once and run the fixed read-only checks, printing one line per check and "
            "optionally writing the versioned check report."
        ),
        epilog=(
            "The checks are read-only: a refused read is reported as failed with its StatusCode "
            "and a missing prerequisite as skipped with its reason. Nothing is written, retried "
            "or assumed.\n"
            "Exit codes: 0 no check failed, 1 a check failed, 2 the input or the connection "
            "was refused."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("report")
    target.add_argument(
        "--output",
        metavar="FILE",
        help="also write the check report: .json (versioned document) or .html (escaped)",
    )
    target.add_argument(
        "--json", action="store_true", help="print the check report document as JSON on stdout"
    )
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def result_line(result: CheckResult) -> str:
    return (
        f"{result.status.upper():7} {result.check_id} — {result.title}: {result.detail}"
        + (f" ({result.duration_ms} ms)" if result.duration_ms else "")
    )


def report_text(run: CheckRun) -> str:
    lines = [result_line(result) for result in run.results]
    lines.append(run.summary())
    return "\n".join(lines)


def write_report(path: Path, run: CheckRun) -> str:
    """Write the report through the one reporting module; the suffix picks the form."""
    suffix = path.suffix.lower()
    if suffix not in REPORT_SUFFIXES:
        raise cli.CliError(
            f"{path.name} is not a report this command writes; use one of "
            + ", ".join(REPORT_SUFFIXES)
        )
    try:
        content = report_json(run) if suffix == ".json" else report_html(run)
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        raise cli.CliError(f"{path} could not be written: {exc}") from exc
    return str(path)


async def run(args: argparse.Namespace) -> int:
    path = Path(args.output) if args.output else None
    if path is not None and path.suffix.lower() not in REPORT_SUFFIXES:
        raise cli.CliError(
            f"{path.name} is not a report this command writes; use one of "
            + ", ".join(REPORT_SUFFIXES)
        )

    async def work(service: WorkbenchService) -> int:
        result = await service.run_checks()
        written = write_report(path, result) if path is not None else ""
        if args.json:
            cli.print_json(report_document(result))
        else:
            print(report_text(result))
            if written:
                print(f"Wrote {written}.")
        return cli.EXIT_OK if result.ok() else cli.EXIT_FAILED

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
