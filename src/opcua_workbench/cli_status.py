"""``opcua-wb-status``: read ServerStatus, BuildInfo and OperationLimits, headless.

It is the headless twin of the **Server status…** editor: one read through
``WorkbenchService.read_server_status``. A fact the server does not state is listed as
not stated, never filled in.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from . import cli
from .exporters import status_document, write_server_status
from .models import ServerStatusSnapshot, isoformat
from .opcua.service import WorkbenchService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-status",
        description=(
            "Connect once and read ServerStatus, BuildInfo and OperationLimits, with the "
            "status of every fact."
        ),
        epilog=(
            "A fact the server does not state (a non-Good StatusCode or a null value) is listed "
            "as not stated, never filled in.\n"
            "Passwords come from --password-env or an interactive prompt, never from the "
            "command line."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("status")
    target.add_argument(
        "--output",
        metavar="FILE",
        help="also write the versioned status document (.json) here",
    )
    target.add_argument(
        "--json", action="store_true", help="print the status document as JSON on stdout"
    )
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def status_lines(snapshot: ServerStatusSnapshot) -> list[str]:
    """The readable text for one status read."""
    lines = [snapshot.summary_text(), f"  Endpoint: {snapshot.endpoint_url}"]
    build = snapshot.build_info
    for label, value in (
        ("ProductUri", build.product_uri),
        ("ManufacturerName", build.manufacturer_name),
        ("SoftwareVersion", build.software_version),
        ("BuildNumber", build.build_number),
        ("BuildDate", isoformat(build.build_date) or ""),
    ):
        if value:
            lines.append(f"  {label}: {value}")
    if snapshot.current_time is not None:
        lines.append(f"  CurrentTime: {isoformat(snapshot.current_time)}")
    if snapshot.start_time is not None:
        lines.append(f"  StartTime: {isoformat(snapshot.start_time)}")
    if snapshot.auditing is not None:
        lines.append(f"  Auditing: {snapshot.auditing}")
    for limit in snapshot.operation_limits:
        if limit.value is None:
            lines.append(f"  {limit.name}: not stated ({limit.status})")
        else:
            lines.append(f"  {limit.name}: {limit.value}")
    for field_name, reason in snapshot.unavailable.items():
        lines.append(f"  {field_name}: not stated ({reason})")
    lines.append(f"  Read at: {isoformat(snapshot.read_at)}")
    return lines


async def run(args: argparse.Namespace) -> int:
    path = Path(args.output) if args.output else None
    if path is not None and path.suffix.lower() != ".json":
        raise cli.CliError("--output must name a .json file for the status document.")

    async def work(service: WorkbenchService) -> int:
        snapshot = await service.read_server_status()
        written = write_server_status(path, snapshot) if path is not None else ""
        if args.json:
            cli.print_json(status_document(snapshot))
        else:
            print("\n".join(status_lines(snapshot)))
            if written:
                print(f"Wrote {written}.")
        return cli.EXIT_OK

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
