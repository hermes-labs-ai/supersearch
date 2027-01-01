"""The receipt of ``supersearch search`` as text for a person: ``--format table``.

Titles, URLs and diagnostics come from the web. Each one is put on a single line without
control or invisible formatting characters, so none of them can steer the terminal or
look like a row of the table.
"""

from __future__ import annotations

from typing import Any
import unicodedata
from urllib.parse import quote

from .sources import _clean

TITLE_CHARS = 200
LABELS = {"ddg": "web (ddg)"}


def _link(url: str) -> str:
    """Percent-encode what may not reach the terminal, so that the link stays the same link."""
    return "".join(
        quote(c, safe="", errors="replace") if c.isspace() or unicodedata.category(c)[0] == "C" else c
        for c in url
    )


def _notes(source: dict[str, Any], query: str) -> list[str]:
    """Everything the receipt says about a source that changes how to read its count."""
    notes = [_clean(text) for text in source["diagnostics"]]
    if source.get("from_cache"):
        notes.append(f"from the local cache, saved {source.get('cached_at')}")
    sent = source.get("query_sent")
    show_text = not source["result_count"] or source["name"] == "github-issues"
    if show_text and sent and sent != query:
        notes.append(f"text sent: {_clean(sent)}")
    return notes


def _summary(receipt: dict[str, Any]) -> str:
    status, count = receipt["status"], receipt["result_count"]
    problems = ", ".join(s["name"] for s in receipt["sources"] if s["status"] != "completed")
    found = f"{count} result{'' if count == 1 else 's'}" if count else "no results"
    return f"{status}: {found}. " + {
        "ok": "Every source answered.",
        "partial": f"Incomplete, because of: {problems}.",
        "no_results": "Every source answered, and none had a match for the text it was sent.",
        "unavailable": f"This does not show that nothing exists. No full answer from: {problems}.",
    }[status]


def format_table(receipt: dict[str, Any]) -> str:
    """One line for each source, then title and link of each result, then one line that sums up.

    The sum comes last, because a long link can push everything above it off the screen.
    """
    names = [LABELS.get(source["name"], source["name"]) for source in receipt["sources"]]
    width = max(12, *map(len, names)) + 2
    lines = []
    for name, source in zip(names, receipt["sources"]):
        first, *more = _notes(source, receipt["query"]) or [""]
        row = f"{name:<{width}}{source['status']:<12}{source['result_count']:<4}{first}"
        lines += [row.rstrip(), *(" " * (width + 16) + note for note in more)]
    for result in receipt["results"]:
        title = _clean(result["title"]) or "(no title)"
        if len(title) > TITLE_CHARS:
            title = title[:TITLE_CHARS] + "…"
        lines += [
            "", f"{result['rank']}. [{', '.join(result['sources'])}] {title}", f"   {_link(result['url'])}"
        ]
    return "\n".join([*lines, "", _summary(receipt)])
