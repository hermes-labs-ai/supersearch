"""Agent-safe CLI for the Product V1 search receipt."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys

from . import __version__
from .product import DEFAULT_SOURCES, available_sources, search, unavailable_sources
from .receipt_coverage import ReceiptError, receipt_problem
from .search_table import format_table


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="supersearch search",
        description=(
            "Fan one query out to public search surfaces under one deadline and "
            "write one versioned JSON receipt, or a readable table, to stdout."
        ),
    )
    parser.add_argument("query", nargs="?", help="query text")
    parser.add_argument(
        "--sources",
        default=",".join(DEFAULT_SOURCES),
        help="comma-separated source names (default: %(default)s; web is another name for ddg). Name github-issues to look up an "
        "error message, not a general question: its first five results held the same error for 9 of 10 "
        "error texts and a cause or fix for 6 (January 1, 2027, judged by one AI reviewer from title and "
        "body). Your text goes to GitHub, so remove paths, names and keys first",
    )
    parser.add_argument(
        "--max-per-source", type=int, default=3, help="result cap per source"
    )
    parser.add_argument(
        "--deadline", type=float, default=15.0, help="total wall-clock deadline"
    )
    parser.add_argument("--serial", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--format", choices=("json", "table"), default="json",
        help="json for programs, table for reading: sources first, then titles and links "
        "(default: %(default)s)",
    )
    parser.add_argument(
        "--pretty", action="store_true", help="indent JSON for human reading"
    )
    parser.add_argument(
        "--list-sources", action="store_true", help="print registered sources as JSON"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--screen", action="store_true",
        help="after retrieval, emit a structurally screened projection (requires [screening])",
    )
    mode.add_argument(
        "--screen-receipt", metavar="FILE",
        help="screen saved Product V1 JSON offline, using - for stdin (requires [screening])",
    )
    parser.add_argument("--version", action="version", version=__version__)
    return parser


MAX_RECEIPT_BYTES = 8 * 1024 * 1024


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReceiptError("a field appears twice in one object")
        result[key] = value
    return result


def _read_receipt(path: str) -> dict:
    if path == "-":
        data = sys.stdin.buffer.read(MAX_RECEIPT_BYTES + 1)
    else:
        with Path(path).open("rb") as stream:
            data = stream.read(MAX_RECEIPT_BYTES + 1)
    if len(data) > MAX_RECEIPT_BYTES:
        raise ReceiptError(f"it is larger than {MAX_RECEIPT_BYTES} bytes")
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)


def main(
    argv: list[str] | None = None, *, exit_process: Callable[[int], None] | None = None
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    offline = args.screen_receipt is not None
    if offline and args.query is not None:
        parser.error("--screen-receipt cannot be combined with a query")
    if args.list_sources and (args.screen or offline):
        parser.error("choose either listing sources or screening results")
    table = args.format == "table"
    if table and (args.pretty or args.list_sources or args.screen or offline):
        parser.error(
            "--format table cannot be combined with --pretty, --list-sources, --screen or "
            "--screen-receipt"
        )
    if args.list_sources:
        print(json.dumps(
            {"sources": available_sources(), "unavailable": unavailable_sources()}, sort_keys=True
        ))
        return 0
    if not offline and not args.query:
        parser.error("query is required unless --list-sources or --screen-receipt is used")

    source_names = [item.strip() for item in args.sources.split(",") if item.strip()]
    receipt_stream = sys.stdout
    errors = sys.stderr
    # Sources and libraries also write what went wrong to stderr as it is. In the table the
    # same reasons stand next to their source, free of terminal codes.
    quiet = redirect_stderr(StringIO()) if table else nullcontext()
    with quiet, redirect_stdout(sys.stderr):
        try:
            if offline:
                receipt = _read_receipt(args.screen_receipt)
            else:
                receipt = search(
                    args.query,
                    sources=source_names,
                    max_per_source=args.max_per_source,
                    deadline_seconds=args.deadline,
                    parallel=not args.serial,
                    rerank=False,
                )
            if args.screen or offline:
                from .screening import screen_receipt

                receipt = screen_receipt(receipt)
                status = 3 if receipt["retrieval"]["status"] == "unavailable" else 0
                if receipt["screening"]["status"] in ("unavailable", "degraded"):
                    status = 4
            else:
                status = 3 if receipt["status"] == "unavailable" else 0
        except (OSError, ValueError, RecursionError) as exc:
            if args.screen or offline:
                why = f" {receipt_problem(exc, args.screen_receipt)}" if offline else ""
                print(f"Unable to screen this search receipt.{why}", file=errors)
            elif isinstance(exc, ValueError):
                print(f"supersearch search: {exc}", file=errors)
            else:
                raise
            return 2

        if table:
            payload = format_table(receipt)
            # A terminal that is not set to UTF-8 gets an escape instead of a crash.
            encoding = getattr(receipt_stream, "encoding", None) or "utf-8"
            payload = payload.encode(encoding, "backslashreplace").decode(encoding)
        elif args.pretty:
            payload = json.dumps(receipt, indent=2, sort_keys=True, allow_nan=False)
        else:
            payload = json.dumps(
                receipt,
                separators=(",", ":"),
                sort_keys=True,
                allow_nan=False,
            )
        # Source/library writes remain redirected until the agent receipt has
        # reached the original stdout stream. The root CLI then flushes and
        # hard-exits, so timed-out daemon adapters cannot append late output.
        receipt_stream.write(payload + "\n")
        receipt_stream.flush()
        if exit_process is not None:
            errors.flush()
            exit_process(status)
        return status


if __name__ == "__main__":
    raise SystemExit(main())
