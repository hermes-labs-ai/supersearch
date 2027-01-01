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


class ReceiptError(ValueError):
    """Why a receipt is not valid. The message never repeats what the receipt contains."""


def require_fields(value: object, what: str, *names: str) -> None:
    if not isinstance(value, dict):
        raise ReceiptError(f"{what} is not a JSON object")
    if missing := [name for name in names if name not in value]:
        raise ReceiptError(f"{what} lacks {', '.join(missing)}")


def require_schema(value: object, version: str, *names: str) -> None:
    if isinstance(value, dict) and value.get("schema_version", version) != version:
        raise ReceiptError(f"its schema_version is not {version}")
    require_fields(value, "it", "schema_version", *names)


def receipt_problem(exc: Exception, path: str) -> str:
    """One sentence on why a saved receipt could not be used, without any of its contents."""
    file = "The input" if path == "-" else "The file"
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return "There is no file at this path."
    if isinstance(exc, IsADirectoryError):
        return "This path is a folder, not a file."
    if isinstance(exc, OSError):
        return f"{file} cannot be read: {exc.strerror or type(exc).__name__}."
    if isinstance(exc, ReceiptError):
        return f"{file} is not a valid receipt: {exc}."
    if isinstance(exc, UnicodeDecodeError):
        return f"{file} is not JSON: it is not UTF-8 text."
    if isinstance(exc, json.JSONDecodeError):
        if not exc.doc.strip():
            return f"{file} is not JSON: it is empty."
        return f"{file} is not JSON: the error is at line {exc.lineno}, column {exc.colno}."
    return f"{file} holds JSON that cannot be read, for example nested too deeply."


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
    for rank, result in enumerate(results, 1):
        require_fields(result, f"result {rank}")
        if "sources" not in result:
            # Coverage-only callers can omit result details.
            unattributed += 1
            continue
        names = result["sources"]
        if not isinstance(names, list) or not names:
            raise ReceiptError(f"the sources of result {rank} are not a list of names")
        seen = set()
        for name in names:
            if not isinstance(name, str) or name in seen or not remaining.get(name):
                raise ReceiptError(f"result {rank} names a source that did not supply it")
            seen.add(name)
            remaining[name] -= 1
    if unattributed > sum(remaining.values()):
        raise ReceiptError("it has more results than its sources found")


def project_coverage(receipt: Any) -> dict[str, Any]:
    """Project coverage fields using only registered source names and fixed states."""
    require_schema(receipt, SCHEMA_VERSION, "status", "result_count", "results", "sources")

    result_count = receipt.get("result_count")
    results = receipt.get("results")
    if not _valid_count(result_count) or not isinstance(results, list) or len(results) != result_count:
        raise ReceiptError("its result_count is not the number of its results")

    sources = receipt.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ReceiptError("its sources are not a list with at least one source")

    seen = set()
    source_coverage = []
    for index, source in enumerate(sources, 1):
        require_fields(source, f"source {index}", "name", "status", "result_count")
        name = source.get("name")
        status = source.get("status")
        count = source.get("result_count")
        if name not in SOURCE_NAMES or name in seen or status not in _SOURCE_STATES or not _valid_count(count):
            raise ReceiptError(f"source {index} has an unknown or repeated name, an unknown status or an invalid result_count")
        if (status in ("failed", "timed_out") and count) or (status == "degraded" and not count):
            raise ReceiptError(f"the status of source {index} does not fit its result_count")
        seen.add(name)
        source_coverage.append({"name": name, "status": status, "result_count": count})

    _check_attributions(results, source_coverage)
    status = _receipt_status(result_count, any(row["status"] != "completed" for row in source_coverage))
    if status != receipt.get("status"):
        raise ReceiptError("its status does not fit its sources and results")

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
        raise ReceiptError("its result_count is not the number of its results")
    urls = set()
    for rank, result in enumerate(results, 1):
        url = result.get("url") if isinstance(result, dict) else None
        if not isinstance(url, str) or not url or url in urls:
            raise ReceiptError(f"the url of result {rank} is missing or repeated")
        urls.add(url)
    return urls


def project_batch_coverage(batch: Any) -> dict[str, Any]:
    """Summarize every angle in order, including ones that never ran."""
    require_schema(batch, "supersearch.batch.v1", "status", "queries", "result_count", "results")
    rows = batch.get("queries")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_QUERIES:
        raise ReceiptError(f"its queries are not a list of 1 to {MAX_QUERIES}")

    queries = []
    urls: set[str] = set()
    seen: set[str] = set()
    for index, row in enumerate(rows, 1):
        require_fields(row, f"query {index}", "id", "query", "status", "receipt")
        if type(row.get("id")) is not int or row["id"] != index:
            raise ReceiptError(f"the id of query {index} is not {index}")
        query = row.get("query")
        if not isinstance(query, str) or not query.strip() or query.strip() in seen:
            raise ReceiptError(f"the text of query {index} is empty or repeated")
        seen.add(query.strip())
        status = row.get("status")
        if status in ("failed", "timed_out", "not_started"):
            if row["receipt"] is not None:
                raise ReceiptError(f"query {index} has a receipt although it did not finish")
            coverage = None
        else:
            receipt = row.get("receipt")
            try:
                coverage = project_coverage(receipt)
            except ReceiptError as exc:
                raise ReceiptError(f"in the receipt of query {index}, {exc}") from None
            if coverage["status"] != status or receipt.get("query") != query:
                raise ReceiptError(f"the receipt of query {index} has another query or status")
            urls.update(_urls(receipt))
        queries.append({"id": index, "status": status, "coverage": coverage})

    problem = any(row["status"] not in ("ok", "no_results") for row in queries)
    status = _receipt_status(len(urls), problem)
    if batch.get("status") != status or _urls(batch) != urls:
        raise ReceiptError("its status or results do not fit its queries")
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
            # As strict as for a file. Text mode can let bytes through that are not UTF-8.
            data = getattr(sys.stdin, "buffer", sys.stdin).read()
            receipt = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        else:
            with Path(args.receipt).open(encoding="utf-8") as stream:
                receipt = json.load(stream)
        coverage = project_batch_coverage(receipt) if args.batch else project_coverage(receipt)
    except (OSError, ValueError, RecursionError) as exc:
        why = receipt_problem(exc, args.receipt)
        print(f"Unable to project coverage from the supplied search receipt. {why}", file=sys.stderr)
        return 2
    print(json.dumps(coverage, indent=2))
    return 0
