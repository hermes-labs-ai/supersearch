"""Rank fictional known-item records and retain source provenance offline."""

import json
import re
from dataclasses import dataclass
from importlib.metadata import version
from statistics import mean
from unittest.mock import patch

from supersearch import SearchResult, fanout_search, product, sources

RELEASE = "0.11.1"
K = 3
STOP = frozenset(["a", "an", "at", "by", "find", "for", "from", "in", "is", "of", "on", "the", "to", "which", "with"])


@dataclass(frozen=True)
class Record:
    key: str
    title: str
    passage: str

    @property
    def url(self):
        return f"https://example.invalid/fictional-bibliography/{self.key}"


TELESCOPE = Record(
    "demo-astro-001",
    "Telescope exposure gap in a time-series log",
    "A calibration note estimates gap boundaries from timestamped telescope observations.",
)
AIRPORT = Record(
    "demo-transport-001",
    "Airport evening delay estimates from sparse logs",
    "This study links sparse arrivals to calendar effects in evening transport logs.",
)
DISTRACTOR = Record(
    "demo-transport-002",
    "Evening airport delay records with sparse arrivals",
    "A background study describes the reporting records and does not estimate delays.",
)
MATERIALS = Record(
    "demo-materials-001",
    "Thermal drift in ceramic strain sensors",
    "An instrument calibration note compares temperature cycles in a kiln.",
)
FIXTURES = {
    "fictional-index": (TELESCOPE, AIRPORT, MATERIALS),
    "fictional-archive": (TELESCOPE, DISTRACTOR),
}
CASES = (
    ("direct", "Which study estimates an exposure gap in a telescope log?", TELESCOPE.key),
    ("distractor", "Find the study on evening airport delay records with sparse arrivals.", AIRPORT.key),
    ("missing", "How were optical constants estimated for comet dust?", "demo-astro-absent"),
)


def words(text):
    return set(re.findall(r"[a-z0-9]+", text.casefold())).difference(STOP)


def lexical_score(query, title, passage):
    terms = words(query)
    return 2 * len(terms & words(title)) + len(terms & words(passage))


class LocalSource:
    def __init__(self, name):
        self.records = FIXTURES[name]

    def search(self, query, max_results):
        scored = [(lexical_score(query, r.title, r.passage), r) for r in self.records]
        ordered = sorted(scored, key=lambda pair: (-pair[0], pair[1].key))
        return [SearchResult(r.title, r.url, r.passage) for score, r in ordered if score][:max_results]


def fixture_search(query):
    fixtures = {
        "fictional-index": lambda: LocalSource("fictional-index"),
        "fictional-archive": lambda: LocalSource("fictional-archive"),
    }
    with (
        patch.object(product, "_source_map", return_value=fixtures),
        patch.object(sources, "_source_map", return_value=fixtures),
    ):
        return fanout_search(query, sources=list(fixtures), max_per_source=3, deadline_seconds=2)


def evaluate_case(case, query, relevant_key):
    receipt = fixture_search(query)
    ranked = []
    for row in receipt["results"]:
        ranked.append({
            "item_key": row["url"].rsplit("/", 1)[-1],
            "title": row["title"],
            "passage": row["snippet"],
            "url": row["url"],
            "score": lexical_score(query, row["title"], row["snippet"]),
            "sources": sorted(row["sources"]),
        })
    ranked.sort(key=lambda row: (-row["score"], row["item_key"]))
    ranked = ranked[:K]
    for rank, row in enumerate(ranked, 1):
        row["rank"] = rank
    relevant_rank = next((r["rank"] for r in ranked if r["item_key"] == relevant_key), None)
    return {
        "case": case,
        "query": query,
        "relevant_key": relevant_key,
        "relevant_rank": relevant_rank,
        "reciprocal_rank": 0.0 if relevant_rank is None else 1.0 / relevant_rank,
        "supersearch_schema": receipt["schema_version"],
        "retrieval_status": receipt["status"],
        "source_receipts": receipt["sources"],
        "ranked_items": ranked,
    }


def evaluate():
    if version("hermes-supersearch") != RELEASE:
        raise RuntimeError(f"Expected published hermes-supersearch {RELEASE}")
    rows = [evaluate_case(*case) for case in CASES]
    return {
        "artifact": "synthetic known-item and source provenance example",
        "supersearch_version": RELEASE,
        "top_k": K,
        "mean_reciprocal_rank_at_k": mean(r["reciprocal_rank"] for r in rows),
        "cases": rows,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2, sort_keys=True))
