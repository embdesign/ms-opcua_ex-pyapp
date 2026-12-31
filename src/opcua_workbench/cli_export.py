"""``opcua-wb-export``: download a bounded address space and write one document.

It is the headless twin of the **Download & export…** editor: the same
``WorkbenchService.download`` walk, the same ``TraversalConfig`` budget and the same
exporters. The output suffix chooses the document — ``.json`` the versioned snapshot,
``.csv`` the flat inventory, ``.xml`` the NodeSet2 document — and everything the walk
cut short is printed, never hidden.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from . import cli, defaults
from .errors import ConfigurationError
from .exporters import write_address_space, write_nodeset2
from .models import AddressSpace, TraversalConfig
from .opcua.service import WorkbenchService

#: The documents this command writes, by output suffix.
EXPORT_SUFFIXES: tuple[str, ...] = (".json", ".csv", ".xml")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-export",
        description=(
            "Connect once, download a bounded part of the address space and write it as a JSON "
            "snapshot, a CSV inventory or a NodeSet2 XML document."
        ),
        epilog=(
            "The output suffix chooses the document: .json is the versioned address-space "
            "snapshot, .csv the flat inventory and .xml the NodeSet2 document.\n"
            "The download is bounded by --max-nodes and --max-depth; reaching the budget is "
            "reported, never hidden, and the document is a bounded observation rather than a "
            "complete inventory.\n"
            "Passwords come from --password-env or an interactive prompt, never from the "
            "command line."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("export")
    target.add_argument(
        "--output",
        metavar="FILE",
        help="file to write (default: <host>-<port>.json in the current directory)",
    )
    target.add_argument(
        "--node",
        action="append",
        metavar="NODEID",
        help="start NodeId; repeat for several roots (default: i=85, the Objects folder)",
    )
    target.add_argument(
        "--max-nodes",
        type=int,
        default=defaults.DEFAULT_DOWNLOAD_MAX_NODES,
        metavar="N",
        help=f"node budget (default: {defaults.DEFAULT_DOWNLOAD_MAX_NODES})",
    )
    target.add_argument(
        "--max-depth",
        type=int,
        default=defaults.DEFAULT_DOWNLOAD_MAX_DEPTH,
        metavar="N",
        help="depth limit, 0 = unlimited (default: 0)",
    )
    target.add_argument(
        "--batch-size",
        type=int,
        default=defaults.DEFAULT_DOWNLOAD_BATCH_SIZE,
        metavar="N",
        help=f"nodes per Browse request (default: {defaults.DEFAULT_DOWNLOAD_BATCH_SIZE})",
    )
    target.add_argument(
        "--concurrency",
        type=int,
        default=defaults.DEFAULT_DOWNLOAD_CONCURRENCY,
        metavar="N",
        help=f"concurrent Browse requests (default: {defaults.DEFAULT_DOWNLOAD_CONCURRENCY})",
    )
    target.add_argument(
        "--values",
        action="store_true",
        help=(
            "also read variable values (off by default: it reads live process data and makes "
            "the document larger)"
        ),
    )
    target.add_argument(
        "--descriptions",
        action="store_true",
        help="also read node descriptions (off by default)",
    )
    target.add_argument(
        "--json",
        action="store_true",
        help="print the download summary as a JSON document on stdout",
    )
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def traversal_config_from_args(args: argparse.Namespace) -> TraversalConfig:
    """The bounded walk this command asks for, normalised by the model."""
    config = TraversalConfig(
        start_node_ids=list(args.node) if args.node else ["i=85"],
        max_nodes=int(args.max_nodes),
        max_depth=int(args.max_depth),
        batch_size=int(args.batch_size),
        concurrency=int(args.concurrency),
        include_values=bool(args.values),
        include_description=bool(args.descriptions),
    )
    try:
        return config.normalised()
    except ConfigurationError as exc:  # a download needs at least one start node
        raise cli.CliError(str(exc)) from exc


def output_path_from_args(args: argparse.Namespace) -> Path:
    path = Path(args.output) if args.output else cli.default_output_path(args.endpoint, ".json")
    if path.suffix.lower() not in EXPORT_SUFFIXES:
        raise cli.CliError(
            f"{path.name} is not a document this command writes; use one of "
            + ", ".join(EXPORT_SUFFIXES)
        )
    return path


def write_document(space: AddressSpace, path: Path) -> str:
    """Write the snapshot through the one exporter its suffix names."""
    if path.suffix.lower() == ".xml":
        return write_nodeset2(path, space)
    return write_address_space(path, space)


def _report(space: AddressSpace, written: str, config: TraversalConfig, as_json: bool) -> None:
    if as_json:
        cli.print_json(
            cli.summary_document(
                "export",
                endpoint=space.endpoint_url,
                output=written,
                nodes=space.node_count,
                edges=space.edge_count,
                roots=list(space.roots),
                namespaces=len(space.namespaces),
                limits_hit=bool(space.limits_hit),
                cancelled=bool(space.cancelled),
                inaccessible=len(space.inaccessible),
                references_not_included=int(space.references_not_included),
                complete=bool(space.complete),
                budget=config.describe(),
            )
        )
        return
    print(f"Wrote {written}: {space.summary_text()}.")
    if not space.complete:
        print(space.coverage_text())


async def run(args: argparse.Namespace) -> int:
    config = traversal_config_from_args(args)
    path = output_path_from_args(args)
    progress = cli.ProgressPrinter(quiet=args.quiet)

    async def work(service: WorkbenchService) -> int:
        space = await service.download(config, progress=progress)
        written = write_document(space, path)
        _report(space, written, config, bool(args.json))
        return cli.EXIT_OK

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
