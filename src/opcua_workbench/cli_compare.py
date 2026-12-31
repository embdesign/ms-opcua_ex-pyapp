"""``opcua-wb-compare``: compare two saved snapshots, offline.

It never connects to a server and never constructs a client: both sides are files this
application wrote (``.json``) or NodeSet2 documents (``.xml``), loaded through the one
dispatcher ``exporters.load_snapshot_file`` and compared by the same ``compare.py`` the
Compare page uses. A scope mismatch (different roots, unread values, a partial
snapshot) is a warning and clears ``like_for_like``, never a difference row.

Exit codes: ``0`` no differences, ``1`` differences were found, ``2`` a file or a flag
was refused.
"""

from __future__ import annotations

import argparse

from . import cli, defaults
from .compare import compare_address_spaces
from .errors import ExportError
from .exporters import comparison_document, load_snapshot_file, write_comparison
from .models import (
    CHANGED,
    ComparisonConfig,
    ComparisonResult,
    Difference,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-compare",
        description=(
            "Compare two saved address-space snapshots by namespace URI and identifier, "
            "offline. Nothing is read from a server and no client is constructed."
        ),
        epilog=(
            "Both sides are files this application wrote: a .json snapshot or a NodeSet2 "
            ".xml document.\n"
            "Exit codes: 0 = no differences, 1 = differences found, 2 = the request was "
            "refused (an unreadable file, an unknown flag).\n"
            "A scope mismatch (different roots, values not read, a partial snapshot) is "
            "reported as a warning and clears 'like-for-like'; it is never a difference."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    sides = parser.add_argument_group("snapshots")
    sides.add_argument(
        "--reference", required=True, metavar="FILE", help="snapshot used as the reference"
    )
    sides.add_argument(
        "--candidate", required=True, metavar="FILE", help="snapshot compared with the reference"
    )
    sides.add_argument(
        "--output", metavar="FILE", help="write the comparison report (.json) here"
    )
    scope = parser.add_argument_group("what to compare")
    scope.add_argument(
        "--no-values",
        action="store_true",
        help="do not compare values (values are compared by default where both sides read them)",
    )
    scope.add_argument(
        "--descriptions",
        action="store_true",
        help="also compare descriptions (off by default)",
    )
    scope.add_argument(
        "--no-references",
        action="store_true",
        help="do not compare references",
    )
    scope.add_argument(
        "--max-differences",
        type=int,
        default=defaults.DEFAULT_COMPARISON_MAX_DIFFERENCES,
        metavar="N",
        help=f"difference rows to list (default: {defaults.DEFAULT_COMPARISON_MAX_DIFFERENCES})",
    )
    scope.add_argument(
        "--json",
        action="store_true",
        help="print the comparison document as JSON on stdout",
    )
    cli.add_output_arguments(parser)
    return parser


def comparison_config_from_args(args: argparse.Namespace) -> ComparisonConfig:
    return ComparisonConfig(
        compare_values=not args.no_values,
        compare_descriptions=bool(args.descriptions),
        compare_references=not args.no_references,
        max_differences=int(args.max_differences),
    ).normalised()


def difference_line(difference: Difference) -> str:
    """One readable line for a difference row."""
    target = (
        f"{difference.node_key}.{difference.attribute}"
        if difference.attribute
        else difference.node_key
    )
    if difference.kind == CHANGED:
        detail = f"{difference.reference_value!r} → {difference.candidate_value!r}"
    else:
        detail = difference.detail
    return f"{difference.label}: {target}" + (f" — {detail}" if detail else "")


def _report(result: ComparisonResult, written: str, as_json: bool) -> None:
    if as_json:
        cli.print_json(comparison_document(result))
        return
    print(result.summary_text())
    print(
        f"Reference: {result.reference_endpoint or 'file'} "
        f"({result.reference_nodes} node(s), roots {', '.join(result.reference_roots) or 'none'})"
    )
    print(
        f"Candidate: {result.candidate_endpoint or 'file'} "
        f"({result.candidate_nodes} node(s), roots {', '.join(result.candidate_roots) or 'none'})"
    )
    for warning in result.warnings:
        print(f"warning: {warning}")
    for difference in result.differences:
        print(difference_line(difference))
    if written:
        print(f"Wrote {written}.")


async def run(args: argparse.Namespace) -> int:
    config = comparison_config_from_args(args)
    try:
        reference = load_snapshot_file(args.reference)
        candidate = load_snapshot_file(args.candidate)
    except ExportError as exc:  # an unreadable or foreign file is the operator's input
        raise cli.CliError(str(exc)) from exc
    result = compare_address_spaces(reference, candidate, config)
    try:
        written = write_comparison(args.output, result) if args.output else ""
    except ExportError as exc:
        raise cli.CliError(str(exc)) from exc
    _report(result, written, bool(args.json))
    return cli.EXIT_FAILED if result.has_differences() else cli.EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
