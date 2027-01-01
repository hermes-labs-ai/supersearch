"""Export status and counts from a saved SuperSearch receipt."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

# Keep receipt replay independent of provider imports. The portable comparison
# tests check these public names against the live adapter registry.
SOURCE_NAMES = (
    "ddg", "hn", "github", "arxiv", "semantic_scholar", "twitter", "x",
    "searxng", "marginalia", "wiby", "qwant", "ecosia", "startpage",
    "eurlex", "lexology", "ssrn", "github_deep", "opencorp", "edgar",
    "github-issues",
)
MAX_QUERIES = 32
SCHEMA_VERSION = "supersearch.search.v1"
COVERAGE_SCHEMA_VERSION = "supersearch.coverage.v1"
_SOURCE_STATES = ("completed", "degraded", "failed", "timed_out")


def _receipt_status(result_count: int, has_problem: bool) -> str:
    if result_count:
        return "partial" if has_problem else "ok"
    return "unavailable" if has_problem else "no_results"


def _valid_count(value: object) -> bool:
    return type(value) is int and value >= 0


def _check_attributions(results: list, sources: list[dict]) -> None:
    # Providers count hits before URL deduplication. Each named provider must
    # have supplied at least one hit for that row, but some hits can be unused.
    remaining = {row["name"]: row["result_count"] for row in sources}
    unattributed = 0
    for result in results:
        if not isinstance(result, dict):
            raise ValueError("Invalid result in search receipt")
        if "sources" not in result:
            # Coverage-only callers can omit result details.
            unattributed += 1
            continue
        names = result["sources"]
        if not isinstance(names, list) or not names:
            raise ValueError("Invalid result sources")
        seen = set()
        for name in names:
            if not isinstance(name, str) or name in seen or not remaining.get(name):
                raise ValueError("Inconsistent result attribution")
            seen.add(name)
            remaining[name] -= 1
    if unattributed > sum(remaining.values()):
        raise ValueError("More results than available source hits")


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

    seen = set()
    source_coverage = []
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("Invalid source in search receipt")
        name = source.get("name")
        status = source.get("status")
        count = source.get("result_count")
        if name not in SOURCE_NAMES or name in seen or status not in _SOURCE_STATES or not _valid_count(count):
            raise ValueError("Invalid source coverage in search receipt")
        if (status in ("failed", "timed_out") and count) or (status == "degraded" and not count):
            raise ValueError("Inconsistent source status and count")
        seen.add(name)
        source_coverage.append({"name": name, "status": status, "result_count": count})

    _check_attributions(results, source_coverage)
    status = _receipt_status(result_count, any(row["status"] != "completed" for row in source_coverage))
    if status != receipt.get("status"):
        raise ValueError("Inconsistent search receipt status")

    return {
        "schema_version": COVERAGE_SCHEMA_VERSION,
        "status": status,
        "result_count": result_count,
        "sources": source_coverage,
    }


def _urls(receipt: dict[str, Any]) -> set[str]:
    results = receipt.get("results")
    count = receipt.get("result_count")
    if not isinstance(results, list) or not _valid_count(count) or len(results) != count:
        raise ValueError("Invalid result count")
    urls = set()
    for result in results:
        url = result.get("url") if isinstance(result, dict) else None
        if not isinstance(url, str) or not url or url in urls:
            raise ValueError("Invalid or duplicate result URL")
        urls.add(url)
    return urls


def project_batch_coverage(batch: Any) -> dict[str, Any]:
    """Summarize every angle in order, including ones that never ran."""
    if not isinstance(batch, dict) or batch.get("schema_version") != "supersearch.batch.v1":
        raise ValueError("Expected a SuperSearch batch v1 receipt")
    rows = batch.get("queries")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_QUERIES:
        raise ValueError("Invalid batch size")

    queries = []
    urls: set[str] = set()
    seen: set[str] = set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] != index:
            raise ValueError("Invalid query ID")
        query = row.get("query")
        if not isinstance(query, str) or not query.strip() or query.strip() in seen:
            raise ValueError("Invalid batch query")
        seen.add(query.strip())
        status = row.get("status")
        if status in ("failed", "timed_out", "not_started"):
            if "receipt" not in row or row["receipt"] is not None:
                raise ValueError("Unexpected query receipt")
            coverage = None
        else:
            receipt = row.get("receipt")
            coverage = project_coverage(receipt)
            if coverage["status"] != status or receipt.get("query") != query:
                raise ValueError("Inconsistent query receipt")
            urls.update(_urls(receipt))
        queries.append({"id": index, "status": status, "coverage": coverage})

    problem = any(row["status"] not in ("ok", "no_results") for row in queries)
    status = _receipt_status(len(urls), problem)
    if batch.get("status") != status or _urls(batch) != urls:
        raise ValueError("Inconsistent batch results")
    return {
        "schema_version": "supersearch.batch-coverage.v1",
        "status": status,
        "result_count": len(urls),
        "queries": queries,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="supersearch receipt-coverage",
        description="Read a saved search receipt offline and print source coverage as JSON.",
    )
    parser.add_argument("--batch", action="store_true", help="Read a saved batch v1 receipt")
    parser.add_argument("receipt", help="Path to a JSON receipt, or - for standard input")
    args = parser.parse_args(argv)
    try:
        if args.receipt == "-":
            receipt = json.load(sys.stdin)
        else:
            with Path(args.receipt).open(encoding="utf-8") as stream:
                receipt = json.load(stream)
        coverage = project_batch_coverage(receipt) if args.batch else project_coverage(receipt)
    except (OSError, ValueError, RecursionError):
        print("Unable to project coverage from the supplied search receipt.", file=sys.stderr)
        return 2
    print(json.dumps(coverage, indent=2))
    return 0
