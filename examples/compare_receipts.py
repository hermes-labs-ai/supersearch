"""Compare two saved SuperSearch v1 receipts without sending a search or printing raw text."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import NamedTuple

from supersearch import receipt_coverage


class Snapshot(NamedTuple):
    query: str
    status: str
    settings: dict | None
    sources: dict
    urls: set[str]


class Batch(NamedTuple):
    status: str
    deadline: float
    queries: list[Snapshot]
    urls: set[str]


def invalid_number(value):
    raise ValueError("Invalid JSON number")


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def load_receipt(path: Path):
    return json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_keys,
        parse_constant=invalid_number,
    )


def valid_deadline(value):
    return type(value) in (int, float) and 0 < value <= 3600


def snapshot(receipt, summary=None) -> Snapshot:
    if summary is None:
        summary = receipt_coverage.project_coverage(receipt)
    query = receipt.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Missing query")

    execution = receipt.get("execution")
    if not isinstance(execution, dict) or execution.get("mode") not in (
        "parallel",
        "serial",
    ):
        raise ValueError("Invalid execution mode")
    deadline = execution.get("deadline_seconds")
    if not isinstance(execution.get("deadline_enforced"), bool) or not valid_deadline(deadline):
        raise ValueError("Invalid deadline")
    settings = {key: execution[key] for key in ("mode", "deadline_seconds", "deadline_enforced")}

    sources = {}
    for row in summary["sources"]:
        state, count = row["status"], row["result_count"]
        if (state in ("failed", "timed_out") and count) or (state == "degraded" and not count):
            raise ValueError("Inconsistent source count")
        sources[row["name"]] = {"status": state, "result_count": count}

    urls = set()
    seen = Counter()
    for result in receipt["results"]:
        if not isinstance(result, dict):
            raise ValueError("Invalid result")
        url, names = result.get("url"), result.get("sources")
        if not isinstance(url, str) or not url.strip() or url in urls:
            raise ValueError("Missing or duplicate URL")
        urls.add(url)
        if (
            not isinstance(names, list)
            or not names
            or not all(isinstance(name, str) and name in sources for name in names)
            or len(set(names)) != len(names)
        ):
            raise ValueError("Invalid result provenance")
        seen.update(names)

    # A provider may return duplicate URLs before the cross-source merge.
    if any(seen[name] > row["result_count"] for name, row in sources.items()):
        raise ValueError("More distinct URLs than the source returned")
    return Snapshot(query, summary["status"], settings, sources, urls)


def batch_snapshot(batch) -> Batch:
    # Check positional IDs, nested query identities, statuses and the exact URL union.
    summary = receipt_coverage.project_batch_coverage(batch)
    deadline = batch.get("deadline_seconds")
    if not valid_deadline(deadline):
        raise ValueError("Invalid batch deadline")
    queries = [
        snapshot(row["receipt"], angle["coverage"])
        if row["receipt"] is not None
        else Snapshot(row["query"], row["status"], None, {}, set())
        for row, angle in zip(batch["queries"], summary["queries"], strict=True)
    ]
    return Batch(batch["status"], deadline, queries, {row["url"] for row in batch["results"]})


def url_counts(old: set[str], new: set[str]) -> dict:
    return {
        "shared": len(old & new),
        "added": len(new - old),
        "removed": len(old - new),
    }


def compare(baseline: Snapshot, candidate: Snapshot) -> dict:
    if baseline.query != candidate.query:
        raise ValueError("Different queries")
    old, new = baseline.sources, candidate.sources
    lost = sorted(
        name
        for name, row in old.items()
        if row["status"] == "completed" and (name not in new or new[name]["status"] != "completed")
    )
    return {
        "baseline_status": baseline.status,
        "candidate_status": candidate.status,
        "changed_settings": None
        if baseline.settings is None or candidate.settings is None
        else [
            key for key in baseline.settings if baseline.settings[key] != candidate.settings[key]
        ],
        "lost_completion": lost,
        "sources": [
            {"name": name, "baseline": old.get(name), "candidate": new.get(name)}
            for name in sorted(old.keys() | new.keys())
        ],
        "url_counts": url_counts(baseline.urls, candidate.urls),
    }


def compare_batches(baseline: Batch, candidate: Batch) -> dict:
    # The scheduler starts queries in input order under a shared deadline.
    pairs = zip(baseline.queries, candidate.queries, strict=True)
    queries = [{"id": index, **compare(old, new)} for index, (old, new) in enumerate(pairs, 1)]
    return {
        "baseline_status": baseline.status,
        "candidate_status": candidate.status,
        "changed_settings": ["deadline_seconds"] if baseline.deadline != candidate.deadline else [],
        "lost_completion": [
            {"id": row["id"], "name": name} for row in queries for name in row["lost_completion"]
        ],
        "queries": queries,
        "url_counts": url_counts(baseline.urls, candidate.urls),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", action="store_true", help="Compare the same ordered batch plan.")
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument(
        "--fail-on-loss",
        action="store_true",
        help="Exit 1 if a completed baseline source is missing or no longer completed.",
    )
    args = parser.parse_args(argv)
    if args.batch and not hasattr(receipt_coverage, "project_batch_coverage"):
        print(
            "Batch comparison requires a SuperSearch build with batch coverage.",
            file=sys.stderr,
        )
        return 2
    kind = "batch" if args.batch else "search"
    read = batch_snapshot if args.batch else snapshot
    compare_runs = compare_batches if args.batch else compare
    snapshots = []
    for label in ("baseline", "candidate"):
        try:
            snapshots.append(read(load_receipt(getattr(args, label))))
        except (OSError, ValueError, RecursionError):
            print(
                f"Cannot read the {label} as a SuperSearch v1 {kind} receipt.",
                file=sys.stderr,
            )
            return 2
    try:
        report = compare_runs(*snapshots)
    except ValueError:
        print(
            "The receipts have different queries. Use the same queries in order.",
            file=sys.stderr,
        )
        return 2
    print(json.dumps(report, indent=2))
    return 1 if args.fail_on_loss and report["lost_completion"] else 0


if __name__ == "__main__":
    sys.exit(main())
