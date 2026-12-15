"""Compare two saved SuperSearch v1 receipts without sending a search or printing raw text."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import NamedTuple

from supersearch.receipt_coverage import project_coverage


class Snapshot(NamedTuple):
    query: str
    status: str
    settings: dict
    sources: dict
    urls: set[str]


def invalid_number(value):
    raise ValueError("Invalid JSON number")


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def snapshot(path: Path) -> Snapshot:
    receipt = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_keys,
        parse_constant=invalid_number,
    )
    summary = project_coverage(receipt)
    query = receipt.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Missing query")

    execution = receipt.get("execution")
    if not isinstance(execution, dict) or execution.get("mode") not in ("parallel", "serial"):
        raise ValueError("Invalid execution mode")
    deadline = execution.get("deadline_seconds")
    if not (
        isinstance(execution.get("deadline_enforced"), bool)
        and type(deadline) in (int, float)
        and 0 < deadline <= 3600
    ):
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


def compare(baseline: Snapshot, candidate: Snapshot) -> dict:
    if baseline.query != candidate.query:
        raise ValueError("Different queries")
    old, new = baseline.sources, candidate.sources
    old_urls, new_urls = baseline.urls, candidate.urls
    lost = sorted(
        name
        for name, row in old.items()
        if row["status"] == "completed" and (name not in new or new[name]["status"] != "completed")
    )
    return {
        "baseline_status": baseline.status,
        "candidate_status": candidate.status,
        "changed_settings": [
            key for key in baseline.settings if baseline.settings[key] != candidate.settings[key]
        ],
        "lost_completion": lost,
        "sources": [
            {"name": name, "baseline": old.get(name), "candidate": new.get(name)}
            for name in sorted(old.keys() | new.keys())
        ],
        "url_counts": {
            "shared": len(old_urls & new_urls),
            "added": len(new_urls - old_urls),
            "removed": len(old_urls - new_urls),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument(
        "--fail-on-loss",
        action="store_true",
        help="Exit 1 if a completed baseline source is missing or no longer completed.",
    )
    args = parser.parse_args(argv)
    snapshots = []
    for label in ("baseline", "candidate"):
        try:
            snapshots.append(snapshot(getattr(args, label)))
        except (OSError, ValueError, RecursionError):
            print(f"Cannot read the {label} as a SuperSearch v1 search receipt.", file=sys.stderr)
            return 2
    try:
        report = compare(*snapshots)
    except ValueError:
        print("The receipts have different queries. Compare the same query.", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 1 if args.fail_on_loss and report["lost_completion"] else 0


if __name__ == "__main__":
    sys.exit(main())
