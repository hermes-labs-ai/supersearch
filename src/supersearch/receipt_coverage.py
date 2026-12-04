"""Export status and counts from a saved SuperSearch receipt."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from .product import SCHEMA_VERSION, _receipt_status, available_sources

COVERAGE_SCHEMA_VERSION = "supersearch.coverage.v1"
_SOURCE_STATES = ("completed", "degraded", "failed", "timed_out")


def _valid_count(value: object) -> bool:
    return type(value) is int and value >= 0


def project_coverage(receipt: Any) -> dict[str, Any]:
    """Project coverage fields using only registered source names and fixed states."""
    if not isinstance(receipt, dict) or receipt.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Expected a SuperSearch search v1 receipt")

    result_count = receipt.get("result_count")
    results = receipt.get("results")
    if not _valid_count(result_count) or not isinstance(results, list) or len(results) != result_count:
        raise ValueError("Invalid search receipt result count")

    sources = receipt.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("Expected at least one source in the search receipt")

    names = available_sources()
    seen = set()
    source_coverage = []
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("Invalid source in search receipt")
        name = source.get("name")
        status = source.get("status")
        count = source.get("result_count")
        if name not in names or name in seen or status not in _SOURCE_STATES or not _valid_count(count):
            raise ValueError("Invalid source coverage in search receipt")
        seen.add(name)
        source_coverage.append({"name": name, "status": status, "result_count": count})

    status = _receipt_status(result_count, any(row["status"] != "completed" for row in source_coverage))
    if status != receipt.get("status"):
        raise ValueError("Inconsistent search receipt status")

    return {
        "schema_version": COVERAGE_SCHEMA_VERSION,
        "status": status,
        "result_count": result_count,
        "sources": source_coverage,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="supersearch receipt-coverage",
        description="Read a saved search receipt offline and print source coverage as JSON.",
    )
    parser.add_argument("receipt", help="Path to a JSON receipt, or - for standard input")
    args = parser.parse_args(argv)
    try:
        if args.receipt == "-":
            receipt = json.load(sys.stdin)
        else:
            with Path(args.receipt).open(encoding="utf-8") as stream:
                receipt = json.load(stream)
        coverage = project_coverage(receipt)
    except (OSError, ValueError, RecursionError):
        print("Unable to project coverage from the supplied search receipt.", file=sys.stderr)
        return 2
    print(json.dumps(coverage, indent=2))
    return 0
