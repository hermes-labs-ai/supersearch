"""
SSRN and Lexology search sources for SuperSearch.

SSRN: https://www.ssrn.com — legal papers, working papers. Blocked, so not searched.
Lexology: https://www.lexology.com — law firm client alerts, practice notes, legal analysis
"""

import requests
from typing import Optional
from dataclasses import dataclass, field

from ddgs import DDGS


# Import or define SearchResult (compatible with SuperSearch)
try:
    from supersearch.diagnostics import error_text, report
    from supersearch.search import SearchResult, web_search
    from supersearch.sources import _read_rows, _required
except ImportError:
    # Fallback definition for standalone testing
    @dataclass
    class SearchResult:
        title: str
        url: str
        snippet: str
        raw_content: Optional[str] = None
        sources: list[str] = field(default_factory=list)
        query_variant: str = ""

    def web_search(ddgs, query, *, max_results, deadline=None):
        return list(ddgs.text(query, max_results=max_results)), []

    def _read_rows(rows, read):
        return [read(row) for row in rows]

    def _required(row, *keys):
        return next(row[key] for key in keys if row.get(key))

    report = print
    error_text = str


# Try to import antidetect, fallback to basic headers
try:
    from supersearch import antidetect
except ImportError:
    class antidetect:
        @staticmethod
        def random_headers():
            return {
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
            }

DEFAULT_ENGINE_TIMEOUT = 10


class SSRNSource:
    """SSRN academic papers. The name stays, so that an existing command gets the reason."""

    unavailable = (
        "SSRN blocks automated searches with a Cloudflare check. Nothing was sent. "
        "Try arxiv or semantic_scholar."
    )

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        raise RuntimeError(self.unavailable)


class LexologySource:
    """
    Search Lexology for legal analysis, client alerts, and practice notes.

    Web: https://www.lexology.com
    Strategy: Search via site: operator on DuckDuckGo, then fetch individual articles
    Status: Search works; direct article fetch returns 403 (likely requires JS/auth)

    Returns search results even if fetch fails, to enable multi-engine result merging.
    """

    accepts_deadline = True

    def search(
        self, query: str, max_results: int = 5, *, deadline: Optional[float] = None
    ) -> list[SearchResult]:
        """
        Search Lexology for legal analysis articles via site: search on DuckDuckGo.

        Args:
            query: Search query (e.g., "EU AI Act Article 14 compliance obligations")
            max_results: Max results to return
            deadline: Optional ``time.monotonic()`` value. Partial hits return by then.

        Returns:
            List of SearchResult objects (search-only; individual articles may require auth)
        """
        try:
            ddgs = DDGS(timeout=DEFAULT_ENGINE_TIMEOUT)
            site_query = f"site:lexology.com {query}"

            hits, notes = web_search(
                ddgs, site_query, max_results=max_results, deadline=deadline
            )
            results = _read_rows(hits, lambda hit: SearchResult(
                title=_required(hit, "title"),
                url=_required(hit, "href"),
                snippet=(hit.get("body") or "")[:150],
            ))

            if len(results) < max_results:
                for note in notes:
                    report(note)
            return results
        except requests.Timeout:
            return [SearchResult(
                title="Lexology Timeout",
                url="https://www.lexology.com",
                snippet="Lexology search timed out",
                sources=["lexology_timeout"],
            )]
        except Exception as e:
            report(f"Lexology search error: {e}")
            return [SearchResult(
                title=f"Lexology Error: {type(e).__name__}",
                url="https://www.lexology.com",
                snippet=error_text(e)[:150],
                sources=["lexology_error"],
            )]

    def fetch(self, url: str) -> Optional[str]:
        """
        Attempt to fetch Lexology article content.

        Status: Articles return 403 (requires JavaScript/authentication)

        Args:
            url: Article URL from Lexology

        Returns:
            Article text if available, None otherwise
        """
        try:
            headers = antidetect.random_headers()
            resp = requests.get(url, headers=headers, timeout=DEFAULT_ENGINE_TIMEOUT)

            if resp.status_code == 403:
                return None

            resp.raise_for_status()

            # Try to extract article text from HTML
            # Most Lexology articles have content in a specific div
            # but this requires proper HTML parsing and may still hit JS/auth walls
            return resp.text[:500]  # Return partial text for inspection
        except Exception:
            return None
