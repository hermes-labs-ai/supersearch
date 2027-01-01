"""Opt-in, local screening of Product V1 search results before model reuse.

This projection withholds whole rows. Structural coverage does not exercise
a canary model or establish that content, sources or URLs are trustworthy.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import product
from .receipt_coverage import (
    SCHEMA_VERSION as SEARCH_SCHEMA, SOURCE_NAMES, ReceiptError, project_coverage, require_fields, require_schema,
)
from .search import _is_web_url

SCHEMA_VERSION = "supersearch.screened.v1"
MAX_RESULTS = 100
MAX_FIELD_CHARS = 4000
_FIELDS = ("title", "url", "snippet")
_EXTERNAL_SCHEMA = "little-canary-external/v1"


def _load_checker() -> tuple[str, Callable[[str], str]]:
    import little_canary

    # Allow only verified pre-v1 filter implementations. Never switch
    # adapters after a constructor failure, malformed result or failed check.
    version = getattr(little_canary, "__version__", None)
    if (
        version in ("0.5.2", "0.6.0")
        and "ExternalScreener" not in getattr(little_canary, "__all__", ())
        and not hasattr(little_canary, "ExternalScreener")
    ):
        structural = little_canary.StructuralFilter()

        def legacy(text: str) -> str:
            result = structural.check(text)
            if result.blocked is True:
                return "signal"
            if result.blocked is False and result.reasons == [] and result.input_sanitized == text:
                return "no_match"
            return "check_failed"

        return f"structural_filter_{version}", legacy

    screener = little_canary.ExternalScreener()

    def external(text: str) -> str:
        result = screener.screen(text).to_dict()
        if type(result) is not dict:
            return "check_failed"
        if result == {
            "schema": _EXTERNAL_SCHEMA,
            "state": "structural_only",
            "coverage": "structural",
            "reason": "no_match",
        }:
            return "no_match"
        if result == {
            "schema": _EXTERNAL_SCHEMA,
            "state": "block",
            "coverage": "structural",
            "reason": "signal",
        }:
            return "signal"
        return "check_failed"

    return "external_v1", external


def _snapshot(receipt: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate projected fields and bind checks to the exact text we return."""
    require_schema(receipt, SEARCH_SCHEMA, "status", "result_count", "results", "sources")
    results = receipt["results"]
    if not isinstance(results, list) or len(results) > MAX_RESULTS:
        raise ReceiptError(f"its results are not a list of at most {MAX_RESULTS}")

    rows = []
    for rank, result in enumerate(results, 1):
        require_fields(result, f"result {rank}", "rank", "sources", *_FIELDS)
        if type(result["rank"]) is not int or result["rank"] != rank:
            raise ReceiptError(f"the rank of result {rank} is not {rank}")
        sources = result.get("sources")
        if not isinstance(sources, list) or not 1 <= len(sources) <= len(SOURCE_NAMES):
            raise ReceiptError(f"the sources of result {rank} are not a list of names")
        text = {field: result.get(field) for field in _FIELDS}
        if not all(type(value) is str for value in text.values()) or not text["url"]:
            raise ReceiptError(f"the title, url or snippet of result {rank} is not text, or the url is empty")
        rows.append({"rank": rank, "sources": sources.copy(), **text})

    coverage = project_coverage(
        {
            "schema_version": receipt.get("schema_version"),
            "status": receipt.get("status"),
            "sources": receipt.get("sources"),
            "result_count": receipt.get("result_count"),
            "results": rows,
        }
    )
    return coverage, rows


def _check_row(row: dict[str, Any], check: Callable[[str], str]) -> tuple[str, str | None, str]:
    for field in _FIELDS:
        text = row[field]
        if not text:  # Product V1 normalizes absent titles and snippets to "".
            continue
        if len(text) > MAX_FIELD_CHARS:
            return "degraded", field, "too_long"
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            return "degraded", field, "invalid_text"
        try:
            reason = check(text)
        except Exception:
            # The exception text can contain both inputs and backend details.
            return "degraded", field, "check_failed"
        if reason == "signal":
            return "block", field, reason
        if reason != "no_match":
            return "degraded", field, "check_failed"
        if field == "url" and not _is_web_url(text):
            return "degraded", field, "invalid_text"
    return "structural_only", None, "no_match"


def screen_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    """Project a Product V1 receipt offline, without altering the original.

    Only nonempty title, URL and snippet strings are screened. Each retained
    row has structural coverage for every nonempty text field. Retrieval
    counts include withheld rows. Invalid coverage or row shapes raise
    ValueError. Screening faults produce explicit, content-free decisions.
    """
    coverage, rows = _snapshot(receipt)
    adapter, status = "not_run", "no_results"
    check = None
    if rows:
        try:
            adapter, check = _load_checker()
            status = "complete"
        except Exception:
            adapter, status = "unavailable", "unavailable"

    decisions = []
    retained = []
    for row in rows:
        if check is None:
            state, field, reason = "unavailable", None, "unavailable"
        else:
            state, field, reason = _check_row(row, check)
        if state == "structural_only":
            retained.append(row)
        elif state == "degraded":
            status = "degraded"
        decisions.append({"rank": row["rank"], "state": state, "field": field, "reason": reason})

    return {
        "schema_version": SCHEMA_VERSION,
        "retrieval": coverage,
        "screening": {
            "mode": "structural",
            "adapter": adapter,
            "status": status,
            "decisions": decisions,
        },
        "result_count": len(retained),
        "results": retained,
    }


def screened_search(query: str, **kwargs: Any) -> dict[str, Any]:
    """Run Product V1 retrieval, then apply local screening outside its deadline."""
    return screen_receipt(product.search(query, **kwargs))
