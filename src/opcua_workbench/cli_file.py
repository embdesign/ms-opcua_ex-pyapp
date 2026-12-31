"""``opcua-wb-file``: read or write one device file (OPC UA Part 20 ``FileType``).

It is the headless twin of the Write & call page's Device file group: the same bounded
``Open``/``Read``/``Write``/``Close`` sequence through ``opcua/file_transfer.py``. **A
read stores nothing on the device**, so it needs no dialog; **a write** needs both
``--confirm`` and the machine-local master enable (off by default), is previewed first,
is sent once chunk by chunk and reads a bounded prefix back as evidence.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from . import cli, defaults
from .opcua.service import WorkbenchService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opcua-wb-file",
        description=(
            "Read one device file (the default) or write one, through the FileType methods the "
            "object itself exposes."
        ),
        epilog=(
            "Without --input the command reads the file into --output (or stdout) and prints a "
            "summary; a read stores nothing on the device, so it needs no --confirm.\n"
            "With --input FILE the text in that file is written to the device: the command "
            "previews the write and needs both --confirm and the application setting \"Allow "
            "guarded operations\" enabled (off by default). This build writes text; a file that "
            "is not UTF-8 is refused. The content is sent once, chunk by chunk, cannot be undone "
            "and a bounded prefix is read back as evidence.\n"
            "Exit codes: 0 the preview, the read or the send succeeded, 1 the device refused or "
            "did not answer, 2 the input or the guard refused before anything was sent."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_version_argument(parser)
    target = parser.add_argument_group("device file")
    target.add_argument("--object", required=True, metavar="NODEID", help="the FileType object node")
    target.add_argument("--output", metavar="FILE", help="write what was read into this file")
    target.add_argument(
        "--input", metavar="FILE", help="text file whose content is written to the device"
    )
    target.add_argument(
        "--max-bytes",
        type=int,
        default=defaults.DEFAULT_FILE_TRANSFER_BYTES,
        metavar="N",
        help=f"read cap in bytes (default: {defaults.DEFAULT_FILE_TRANSFER_BYTES})",
    )
    target.add_argument(
        "--chunk-bytes",
        type=int,
        default=defaults.DEFAULT_FILE_CHUNK_BYTES,
        metavar="N",
        help=f"one Read/Write request in bytes (default: {defaults.DEFAULT_FILE_CHUNK_BYTES})",
    )
    target.add_argument("--json", action="store_true", help="print a JSON document on stdout")
    cli.add_guard_argument(parser)
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def read_document(result: Any) -> dict[str, Any]:
    return {
        "node_id": result.node_id,
        "outcome": result.outcome.value,
        "status": result.status,
        "size": result.size,
        "chunks": result.chunks,
        "truncated": bool(result.truncated),
        "max_bytes": result.max_bytes,
        "sha256": result.sha256,
        "authority": result.authority,
        "notes": list(result.notes),
        "text": result.text() if result.read else "",
        "describe": result.describe(),
    }


def write_preview_document(preview: Any) -> dict[str, Any]:
    return {
        "node_id": preview.node_id,
        "size": preview.size,
        "sha256": preview.sha256,
        "chunk_bytes": preview.chunk_bytes,
        "max_bytes": preview.max_bytes,
        "read_back_bytes": preview.read_back_bytes,
        "methods": list(preview.methods),
        "problem": preview.problem,
        "warnings": list(preview.warnings),
        "describe": preview.describe(),
    }


def write_result_document(result: Any) -> dict[str, Any]:
    return {
        "node_id": result.node_id,
        "outcome": result.outcome.value,
        "status": result.status,
        "size": result.size,
        "chunks": result.chunks,
        "read_back_bytes": result.read_back_bytes,
        "read_back_matches": result.read_back_matches,
        "authority": result.authority,
        "notes": list(result.notes),
        "describe": result.describe(),
    }


def _read_input_text(path_text: str) -> str:
    """The text to write: the file must be UTF-8, because this build writes text."""
    path = Path(path_text)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise cli.CliError(f"{path} could not be read: {exc}") from exc
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise cli.CliError(
            f"{path} is not UTF-8 text at offset {exc.start}; this build writes device-file "
            "text only and nothing was sent."
        ) from exc


async def _read(args: argparse.Namespace, service: WorkbenchService) -> int:
    result = await service.read_device_file(
        args.object, max_bytes=int(args.max_bytes), chunk_bytes=int(args.chunk_bytes)
    )
    ok = result.read
    if args.json:
        cli.print_json(cli.summary_document("file", mode="read", result=read_document(result)))
        return cli.EXIT_OK if ok else cli.EXIT_FAILED
    if not ok:
        print(result.describe())
        return cli.EXIT_FAILED
    if args.output:
        try:
            Path(args.output).write_bytes(result.data)
        except OSError as exc:
            raise cli.CliError(f"{args.output} could not be written: {exc}") from exc
        print(result.describe())
        return cli.EXIT_OK
    print(result.describe(), file=sys.stderr)
    text = result.text()
    print(text, end="" if text.endswith("\n") else "\n")
    return cli.EXIT_OK


async def _write(args: argparse.Namespace, service: WorkbenchService, authority: Any) -> int:
    text = _read_input_text(args.input)
    preview = await service.file_write_preview(
        args.object, text, chunk_bytes=int(args.chunk_bytes)
    )
    if not preview.can_send:
        if args.json:
            cli.print_json(
                cli.summary_document(
                    "file", mode="write", sent=False, preview=write_preview_document(preview)
                )
            )
        else:
            print(preview.describe())
            print("Nothing was sent: the write was refused before sending.")
        return cli.EXIT_USAGE
    if authority is None:
        if args.json:
            cli.print_json(
                cli.summary_document(
                    "file", mode="write", sent=False, preview=write_preview_document(preview)
                )
            )
        else:
            print(preview.describe())
            print("Preview only: nothing was sent. Pass --confirm to write the file once.")
        return cli.EXIT_OK
    result = await service.write_device_file(preview, authorization=authority)
    if args.json:
        cli.print_json(
            cli.summary_document(
                "file",
                mode="write",
                sent=True,
                preview=write_preview_document(preview),
                result=write_result_document(result),
            )
        )
    else:
        print(preview.describe())
        print(result.describe())
    return cli.EXIT_OK if result.wrote else cli.EXIT_FAILED


async def run(args: argparse.Namespace) -> int:
    if args.output and args.input:
        raise cli.CliError("--output (a read) and --input (a write) cannot be combined.")
    writing = bool(args.input)
    authority = cli.require_guard(args) if (writing and args.confirm) else None

    async def work(service: WorkbenchService) -> int:
        if writing:
            return await _write(args, service, authority)
        return await _read(args, service)

    return await cli.run_with_service(args, work)


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code, never raises for expected problems."""
    return cli.run_command(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover - module execution path
    raise SystemExit(main())
