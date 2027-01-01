"""Run caller-supplied search angles under one shared deadline."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from contextlib import redirect_stdout
from fractions import Fraction
import json
from queue import Empty, Queue
import sys
from threading import Event, Thread
import time
from typing import Any

from .diagnostics import report
from .product import DEFAULT_SOURCES, _receipt_status, _validate, search
from .receipt_coverage import MAX_QUERIES
from .sources import DEFAULT_PARALLEL_TIMEOUT, source_name

MAX_WORKERS = 4
RANK_CONSTANT = 60


def _merge_results(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fuse exact URLs by reciprocal rank and retain each original observation."""
    matches: dict[str, dict[str, Any]] = {}
    for row in rows:
        receipt = row["receipt"]
        if receipt is None:
            continue
        for result in receipt["results"]:
            url = result["url"]
            if url not in matches:
                matches[url] = {
                    "url": url,
                    "title": result["title"],
                    "snippet": result["snippet"],
                    "score": Fraction(0),
                    "sources": [],
                    "observations": [],
                }
            match = matches[url]
            match["score"] += Fraction(1, RANK_CONSTANT + result["rank"])
            for source in result["sources"]:
                if source not in match["sources"]:
                    match["sources"].append(source)
            match["observations"].append(
                {
                    "query_id": row["id"],
                    "rank": result["rank"],
                    "sources": result["sources"],
                }
            )
    # Keep exact ties in first-seen order. Round only for the JSON receipt.
    ordered = sorted(matches.values(), key=lambda item: item["score"], reverse=True)
    for rank, match in enumerate(ordered, 1):
        match["score"] = float(match["score"])
        match["rank"] = rank
    return ordered


def batch_search(
    queries: Sequence[str],
    *,
    sources: Sequence[str] | None = None,
    max_per_source: int = 3,
    deadline_seconds: float = DEFAULT_PARALLEL_TIMEOUT,
    workers: int = MAX_WORKERS,
) -> dict[str, Any]:
    """Search distinct queries and retain each source receipt in input order.

    Workers use the remaining batch time. A query that was never sent has
    status `not_started`. A returned receipt may contain partial source results.
    """
    if isinstance(queries, str) or not 1 <= len(queries) <= MAX_QUERIES:
        raise ValueError(f"batch requires between 1 and {MAX_QUERIES} queries")
    if type(workers) is not int or not 1 <= workers <= MAX_WORKERS:
        raise ValueError(f"workers must be between 1 and {MAX_WORKERS}")
    requested = [source_name(name) for name in (DEFAULT_SOURCES if sources is None else sources)]
    for query in queries:
        _validate(query, requested, max_per_source, deadline_seconds)
    normalized = [query.strip() for query in queries]
    if len(set(normalized)) != len(normalized):
        raise ValueError("batch queries must be distinct after trimming whitespace")

    rows = [
        {"id": index, "query": query, "status": "not_started", "receipt": None}
        for index, query in enumerate(normalized, 1)
    ]
    started = time.monotonic()
    until = started + deadline_seconds
    # Give the nested source receipt a small window to return its partial results.
    reserve = min(0.05, deadline_seconds / 5)
    entered = [Event() for _ in rows]
    finished: Queue[tuple[int, str, dict[str, Any] | None]] = Queue()

    def run_one(index: int) -> None:
        remaining = until - time.monotonic() - reserve
        if remaining <= 0:
            finished.put((index, "not_started", None))
            return
        try:
            entered[index].set()
            receipt = search(
                normalized[index],
                sources=requested,
                max_per_source=max_per_source,
                deadline_seconds=remaining,
            )
        except Exception as exc:
            # A worker failure must not prevent siblings from returning receipts.
            report(f"SuperSearch batch query {index + 1}: {type(exc).__name__}")
            finished.put((index, "failed", None))
            return
        finished.put((index, receipt["status"], receipt))

    next_index = 0
    pending = 0
    while next_index < len(rows) or pending:
        while next_index < len(rows) and pending < workers and time.monotonic() < until - reserve:
            Thread(target=run_one, args=(next_index,), daemon=True).start()
            next_index += 1
            pending += 1
        remaining = until - time.monotonic()
        if not pending or remaining <= 0:
            break
        try:
            index, status, receipt = finished.get(timeout=remaining)
        except Empty:
            break
        rows[index].update(status=status, receipt=receipt)
        pending -= 1

    for row, event in zip(rows, entered):
        if row["status"] == "not_started" and event.is_set():
            row["status"] = "timed_out"

    results = _merge_results(rows)
    problem = any(row["status"] not in {"ok", "no_results"} for row in rows)
    return {
        "schema_version": "supersearch.batch.v1",
        "status": _receipt_status(len(results), problem),
        "deadline_seconds": deadline_seconds,
        "duration_ms": round((time.monotonic() - started) * 1000, 3),
        "queries": rows,
        "result_count": len(results),
        "results": results,
    }


def main(
    argv: list[str] | None = None, *, exit_process: Callable[[int], None] | None = None
) -> int:
    parser = argparse.ArgumentParser(
        prog="supersearch batch",
        description="Search several queries under one deadline and print their evidence.",
    )
    parser.add_argument("queries", nargs="+", help="public query text, one argument per query")
    parser.add_argument("--sources", default=",".join(DEFAULT_SOURCES))
    parser.add_argument("--max-per-source", type=int, default=3)
    parser.add_argument("--deadline", type=float, default=DEFAULT_PARALLEL_TIMEOUT)
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--pretty", action="store_true")
    args = parser.parse_args(argv)
    sources = [name.strip() for name in args.sources.split(",") if name.strip()]
    stdout = sys.stdout
    with redirect_stdout(sys.stderr):
        try:
            receipt = batch_search(
                args.queries,
                sources=sources,
                max_per_source=args.max_per_source,
                deadline_seconds=args.deadline,
                workers=args.workers,
            )
        except ValueError as exc:
            parser.error(str(exc))
        stdout.write(json.dumps(receipt, indent=2 if args.pretty else None, allow_nan=False) + "\n")
        stdout.flush()
        status = 3 if receipt["status"] == "unavailable" else 0
        if exit_process is not None:
            sys.stderr.flush()
            exit_process(status)
        return status
