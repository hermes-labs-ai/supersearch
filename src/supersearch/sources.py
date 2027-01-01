"""
Additional search sources for SuperSearch.

Each source implements the same interface as DuckDuckGoSearch:
    search(query: str, max_results: int) -> list[SearchResult]

Sources:
    - HackerNewsSearch: Algolia HN API (no auth, real-time)
    - GitHubSearch: GitHub Search API (token optional; search-specific rate limits)
    - GitHubIssuesSearch: GitHub issues by error message (no login, only when named)
    - ArxivSearch: arXiv API (no auth, academic papers)
    - SemanticScholarSearch: Semantic Scholar API (no auth, academic)
    - TwitterSearch: Twitter/X via ddgs site-scoped search (no auth, real-time)
    - SearXNGSearch: Self-hosted SearXNG meta-search (optional, best coverage)
"""

from collections import Counter
from collections.abc import Callable, Iterable
import json
import os
import queue as _queue
import re
import threading
import time
import unicodedata
import requests
import xml.etree.ElementTree as ET
from typing import Any, Optional
from .search import SearchResult, _is_web_url
from . import __version__, antidetect, trace
from .public_http import no_login
from .diagnostics import capture_diagnostics, report, request_error

# Per-engine timeouts (seconds). Individual engines should fail independently;
# if one is slow, the orchestrator should move on without it.
DEFAULT_ENGINE_TIMEOUT = 10
DEFAULT_PARALLEL_TIMEOUT = 15

# Sent to the public APIs of Hacker News, GitHub, arXiv and Semantic Scholar, so they can tell
# who is calling.
API_USER_AGENT = f"supersearch/{__version__} (+https://github.com/hermes-labs-ai/supersearch)"


# ---------------------------------------------------------------------------
# Query trimming for AND-logic APIs (HN Algolia, GitHub Search)
# Long queries (7+ words) return zero results because every word must match.
# This extracts the most important keywords after removing stop words.
# ---------------------------------------------------------------------------

_STOP_WORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "will",
        "would",
        "could",
        "should",
        "may",
        "might",
        "shall",
        "can",
        "need",
        "dare",
        "ought",
        "used",
        "to",
        "of",
        "in",
        "for",
        "on",
        "with",
        "at",
        "by",
        "from",
        "as",
        "into",
        "through",
        "during",
        "before",
        "after",
        "above",
        "below",
        "between",
        "out",
        "off",
        "over",
        "under",
        "again",
        "further",
        "then",
        "once",
        "here",
        "there",
        "when",
        "where",
        "why",
        "how",
        "all",
        "each",
        "every",
        "both",
        "few",
        "more",
        "most",
        "other",
        "some",
        "such",
        "no",
        "nor",
        "not",
        "only",
        "own",
        "same",
        "so",
        "than",
        "too",
        "very",
        "just",
        "because",
        "but",
        "and",
        "or",
        "if",
        "while",
        "although",
        "though",
        "that",
        "this",
        "these",
        "those",
        "what",
        "which",
        "who",
        "whom",
        "its",
        "it",
        "i",
        "me",
        "my",
        "we",
        "our",
        "you",
        "your",
        "he",
        "him",
        "his",
        "she",
        "her",
        "they",
        "them",
        "their",
        "about",
        "up",
        "down",
        "any",
        "much",
        "many",
        "also",
        "well",
        "still",
    }
)


def _trim_query(query: str, max_keywords: int = 5) -> str:
    """Extract up to max_keywords content words from a query, dropping stop words."""
    words = query.split()
    if len(words) <= max_keywords:
        return query
    keywords = [w for w in words if w.lower() not in _STOP_WORDS]
    if not keywords:
        return query
    return " ".join(keywords[:max_keywords])


# ---------------------------------------------------------------------------
# Reading answers. Every source goes through these checks, so that a refusal or an answer
# that cannot be read never counts as a search without matches.
# ---------------------------------------------------------------------------


QUOTE_CHARS = 200


def _clean(value: object) -> str:
    """Text from a service on one line, without control or invisible formatting characters."""
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    kept = (" " if c.isspace() else c for c in text if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join("".join(kept).split())


def _messages(fields: dict) -> list[str]:
    """What ``message`` and ``detail`` say, other than that all is well."""
    texts = [_clean(fields[key]) for key in ("message", "detail") if fields.get(key)]
    return [text for text in texts if text and text.casefold() not in ("ok", "success")]


def _stated_error(fields: dict) -> str:
    """The error that the structure of an API answer states, or an empty string.

    That is an error field with content, a failing status, or ``success`` false. The wording of
    a message is never judged, because an unknown refusal would pass for an empty answer.
    """
    signs = [_clean(fields[key]) for key in ("error", "errors", "error_message", "error_code") if fields.get(key)]
    for key in ("status", "code", "status_code", "statusCode"):
        value = str(fields.get(key, "")).strip().lower()
        if value in ("error", "fail", "failed", "failure") or (value.isdecimal() and int(value) >= 400):
            signs.append(f"{key} {value}")
    signs += [f"{key} is false" for key in ("success", "ok") if fields.get(key) is False]
    return next((sign[:QUOTE_CHARS] for sign in signs if sign), "")


def _expected_list(data: object, key: str, total: str | None = None) -> list:
    """Return the result list of an API answer, or raise if it is not one.

    An error next to an empty list is a failure, and an error next to results is reported.
    An empty list is also a failure if the match count in the field ``total`` is not zero.
    Any other message goes to the trace, and :func:`_quote_messages` puts it in the receipt.
    ``key`` can be a path, such as ``data.result.items``.
    """
    rows, error = data, ""
    messages: list[str] = []
    for key in key.split("."):
        if isinstance(rows, dict):
            error = error or _stated_error(rows)
            messages += _messages(rows)
        rows = rows.get(key) if isinstance(rows, dict) else None
    quotes = ", ".join(_quote(text) for text in dict.fromkeys(messages))
    said = f". The source sent this message: {quotes}" if quotes else ""
    if not isinstance(rows, list):
        raise ValueError(f"unexpected response without a list of {key}{error and f': {error}'}{said}")
    if error:
        error += said
        if not rows:
            raise ValueError(f"empty list of {key} next to an error: {error}")
        report(f"The answer holds results and an error: {error}")
        return rows
    count = data.get(total) if total and isinstance(data, dict) and not rows else None
    if count is not None and (type(count) is not int or count != 0):
        raise ValueError(f"empty list of {key} although the service reports {count} matches{said}")
    if messages and not trace.service_messages(messages):
        report(f"The source sent this message: {quotes}")  # There is no receipt.
    return rows


def _quote(text: str) -> str:
    return f"{json.dumps(text[:QUOTE_CHARS], ensure_ascii=False)} (untrusted text from the service)"


def _quote_messages(traced: trace.SourceTrace, found: bool) -> list[str]:
    """Quote what a service said next to its answer."""
    intro = "note: answered with results and" if found else "no results, and the source sent"
    return [f"{intro} this message: {_quote(text)}" for text in dict.fromkeys(traced.messages)]


def _read_rows(rows: Iterable, read: Callable[[Any], Any], limit: int | None = None) -> list:
    """Convert result rows with ``read``, and report how many it could not read.

    ``limit`` stops the reading once there are that many results.
    """
    results: list = []
    unreadable = 0
    for row in rows:
        if limit is not None and len(results) >= limit:
            break
        try:
            results.append(read(row))
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            unreadable += 1
    if unreadable:
        report(f"Skipped {unreadable} result(s) that could not be read")
    return results


def _required(row: dict, *keys: str) -> str:
    """The first of these fields that has a value. A row without its link or ID is unreadable."""
    for key in keys:
        value = row.get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
            return str(value)
    raise ValueError(f"no {' or '.join(keys)}")


def _is_public(repository: object) -> bool:
    """Whether GitHub marks a repository as public. Without a mark, assume it is not."""
    return (
        isinstance(repository, dict)
        and repository.get("private") is False
        and repository.get("visibility", "public") == "public"
    )


def _public_only(items: list, repository_key: str | None = None) -> list:
    """Drop repositories that a login can see and the public cannot. Say how many, not which."""
    public = [
        item for item in items
        if isinstance(item, dict) and _is_public(item.get(repository_key) if repository_key else item)
    ]
    if left_out := len(items) - len(public):
        report(f"GitHub search left out {left_out} result(s) not marked as public")
    return public


# ---------------------------------------------------------------------------
# Hacker News (via Algolia API)
# ---------------------------------------------------------------------------


class HackerNewsSearch:
    """
    Search Hacker News via Algolia API.
    No auth required. Real-time index.

    Use for: finding HN threads, Show HN posts, discussions about specific topics.
    """

    BASE_URL = "https://hn.algolia.com/api/v1/search"

    def search(
        self, query: str, max_results: int = 5, search_type: str = "story"
    ) -> list[SearchResult]:
        """
        Search HN stories and comments.

        Args:
            query: Search query
            max_results: Max results to return
            search_type: 'story', 'comment', or 'show_hn'
        """
        query = _trim_query(query, max_keywords=5)
        params = {
            "query": query,
            "tags": search_type,
            "hitsPerPage": max_results,
        }
        try:
            trace.query_sent(query)
            resp = requests.get(
                self.BASE_URL,
                params=params,
                headers={"User-Agent": API_USER_AGENT, "Accept": "application/json"},
                timeout=DEFAULT_ENGINE_TIMEOUT,
            )
            resp.raise_for_status()
            return _read_rows(_expected_list(resp.json(), "hits", total="nbHits"), self._read)
        except requests.Timeout:
            report("HN search timeout")
            return []
        except Exception as e:
            report(f"HN search error: {e}")
            return []

    @staticmethod
    def _read(hit: dict) -> SearchResult:
        url = f"https://news.ycombinator.com/item?id={_required(hit, 'objectID')}"
        title = hit.get("title") or (hit.get("comment_text") or "")[:80] or "HN Comment"
        points = hit.get("points", 0)
        num_comments = hit.get("num_comments", 0)
        snippet = f"{points} pts | {num_comments} comments | by {hit.get('author', '?')}"
        return SearchResult(title=title, url=url, snippet=snippet)

    def get_thread(self, item_id: str) -> Optional[dict]:
        """Fetch a specific HN thread by item ID."""
        try:
            resp = requests.get(
                f"https://hn.algolia.com/api/v1/items/{item_id}",
                headers={"User-Agent": API_USER_AGENT},
                timeout=10,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            report(f"HN thread fetch error: {e}")
            return None


# ---------------------------------------------------------------------------
# GitHub Search
# ---------------------------------------------------------------------------


class GitHubSearch:
    """
    Search GitHub repos, code, and issues via GitHub Search API.
    Uses GITHUB_TOKEN if available. Repository search is limited to 10 requests
    per minute unauthenticated or 30 authenticated; code search differs.
    """

    BASE_URL = "https://api.github.com/search"

    def __init__(self):
        # A line break from copying the token would make the header invalid.
        self.token = "".join(os.environ.get("GITHUB_TOKEN", "").split()) or None
        self.extra_headers = {
            "User-Agent": API_USER_AGENT,
            "Accept": "application/vnd.github+json",
        }
        if self.token:
            self.extra_headers["Authorization"] = f"Bearer {self.token}"

    def search(
        self, query: str, max_results: int = 5, kind: str = "repositories"
    ) -> list[SearchResult]:
        """
        Search GitHub.

        Args:
            query: Search query
            max_results: Max results
            kind: 'repositories', 'code', 'issues', 'commits'

        Only public repositories are returned, whatever the token can see.
        """
        query = _trim_query(query, max_keywords=4)
        headers = dict(self.extra_headers)
        if kind == "repositories" and self.token:
            query += " is:public"
        elif kind == "issues":
            # An issue does not say whether its repository is private, so search logged out.
            headers.pop("Authorization", None)
        try:
            trace.query_sent(query)
            resp = requests.get(
                f"{self.BASE_URL}/{kind}",
                params={"q": query, "per_page": max_results},
                headers=headers,
                auth=no_login,
                allow_redirects=False,
                timeout=DEFAULT_ENGINE_TIMEOUT,
            )
            if resp.status_code == 429 or (
                resp.status_code == 403 and (
                    resp.headers.get("X-RateLimit-Remaining") == "0"
                    or bool(resp.headers.get("Retry-After"))
                )
            ):
                details = []
                for header in ("Retry-After", "X-RateLimit-Reset"):
                    value = resp.headers.get(header, "")
                    if value.isascii() and value.isdigit():
                        details.append(f"{header}={value}")
                suffix = f" ({', '.join(details)})" if details else ""
                report(f"GitHub search throttled: HTTP {resp.status_code}{suffix}")
                return []
            resp.raise_for_status()
            data = resp.json()
            items = _expected_list(data, "items", total="total_count")
            if kind != "issues":
                items = _public_only(items, None if kind == "repositories" else "repository")
            if data.get("incomplete_results"):
                report(
                    "GitHub search incomplete: GitHub stopped at its own time limit, "
                    "so matches may be missing"
                )

            def read(item: dict) -> SearchResult:
                url = _required(item, "html_url")
                if kind == "repositories":
                    title = item.get("full_name", "")
                    snippet = f"⭐ {item.get('stargazers_count', 0)} | {item.get('description') or ''}"
                elif kind == "issues":
                    title = item.get("title", "")
                    snippet = f"[{item.get('state', '')}] {(item.get('body') or '')[:120]}"
                else:
                    title = item.get("name") or item.get("path") or item.get("sha", "")[:8]
                    snippet = item.get("repository", {}).get("full_name", "")
                return SearchResult(title=title, url=url, snippet=snippet)

            return _read_rows(items, read)
        except Exception as e:
            report(f"GitHub search error: {e}")
            return []


ISSUE_QUERY_CHARS = 200  # GitHub refuses more than 256 characters.


def _issue_query(text: str) -> str:
    """The words of an error text, which GitHub must all find in one issue.

    Punctuation goes, because ``name:``, quotes and a leading ``-`` are commands to GitHub, and so
    are AND, OR and NOT in capitals ("NOT NULL constraint failed"). A long text is cut after a word.
    """
    words = [word.lstrip("-") for word in re.sub(r"[^\w.\-/']+", " ", text).split()]
    words = [w.lower() if w in ("AND", "OR", "NOT") else w for w in words if re.search(r"\w", w)]
    query = " ".join(words)
    if len(query) > ISSUE_QUERY_CHARS:
        query = query[: ISSUE_QUERY_CHARS + 1].rpartition(" ")[0] or query[:ISSUE_QUERY_CHARS]
    return query


def _only_number_matches(query: str, issue: dict) -> bool:
    """Whether the issue's number is a word of the query, and under half of the other words are in its text."""
    words = [word.strip(".-/'") for word in query.split()]
    if str(issue.get("number")) not in words:
        return False
    others = [word for word in words if not word.isdecimal()]
    text = f"{issue.get('title') or ''}\n{issue.get('body') or ''}"
    # ASCII boundaries, because Chinese and Japanese put no spaces between words.
    found = [w for w in others if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.ASCII | re.IGNORECASE)]
    return len(found) * 2 < len(others)


def _try_again(headers: Any) -> str:
    """When GitHub says the next search is allowed, or an empty string."""
    now = time.time()
    for header, start in (("Retry-After", now), ("X-RateLimit-Reset", 0)):
        value = str(headers.get(header, ""))
        if value.isascii() and value.isdigit() and len(value) < 12:
            at = start + int(value)
            if at <= now:
                return " You can try again now."
            clock = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(at))
            return f" Try again after {clock} UTC, in {round(at - now)} seconds."
    return ""


class GitHubIssuesSearch:
    """Find public GitHub issues by error message. Pull requests are left out.

    It never uses a login, because GitHub does not say whether an issue it can see is private.
    """

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        words = _issue_query(query)
        if not words:
            report("GitHub issue search needs at least one word. Nothing was sent.")
            return []
        sent = f"{words} is:issue"
        try:
            trace.query_sent(sent)
            resp = requests.get(
                f"{GitHubSearch.BASE_URL}/issues",
                params={"q": sent, "per_page": max_results},
                headers={"User-Agent": API_USER_AGENT, "Accept": "application/vnd.github+json"},
                auth=no_login,
                allow_redirects=False,
                timeout=DEFAULT_ENGINE_TIMEOUT,
            )
            if resp.status_code != 200:
                report(f"GitHub refused the issue search: {self._refusal(resp)}")
                return []
            data = resp.json()
            items = _expected_list(data, "items", total="total_count")
            if data.get("incomplete_results"):
                report(
                    "GitHub search incomplete: GitHub stopped at its own time limit, "
                    "so matches may be missing"
                )
            issues = [item for item in items if isinstance(item, dict)]
            if issues and all(_only_number_matches(words, issue) for issue in issues):
                report(
                    "All returned issue numbers occur in your search text. GitHub may have matched those "
                    "numbers alone. Try again without line numbers or ports."
                )
            return _read_rows(items, self._read)
        except Exception as e:
            report(f"GitHub issue search error: {e}")
            return []

    @staticmethod
    def _refusal(resp: Any) -> str:
        reason = f"HTTP {resp.status_code}."
        limited = resp.headers.get("X-RateLimit-Remaining") == "0" or resp.headers.get("Retry-After")
        if resp.status_code == 429 or (resp.status_code == 403 and limited):
            return (
                f"{reason} Too many searches. Without a login GitHub allows about 10 a minute for "
                f"everyone at your internet address.{_try_again(resp.headers)}"
            )
        try:
            said = _messages(resp.json())
        except Exception:
            said = []
        return f"{reason} It said: {_quote(said[0])}" if said else reason

    @staticmethod
    def _read(item: dict) -> SearchResult:
        state = str(item.get("state") or "state unknown")
        if item.get("state_reason") in ("not_planned", "duplicate"):
            state += f", {item['state_reason'].replace('_', ' ')}"
        return SearchResult(
            title=f"[{state}] {item.get('title') or ''}",
            url=_required(item, "html_url"),
            snippet=f"{item.get('comments', 0)} comments | {(item.get('body') or '')[:200]}",
        )


# ---------------------------------------------------------------------------
# arXiv
# ---------------------------------------------------------------------------


# Process-local only: separate processes/hosts must coordinate their own access.
_ARXIV_LOCK = threading.Lock()
_ARXIV_LAST_REQUEST = None
_ARXIV_INTERVAL = 3.0


def _arxiv_query(query: str) -> str:
    """Translate plain text into fielded AND terms; retain explicit field syntax."""
    unquoted, quote_count = re.subn(r'"[^"]*"', "", query)
    if query.count('"') != 2 * quote_count:
        raise ValueError("unclosed quoted phrase")
    if re.search(r"(?i)(?:^|[\s(])(?:all|ti|au|abs|co|jr|cat|rn|id|submittedDate|lastUpdatedDate):", unquoted):
        return query
    if re.search(r"\b(?:AND|OR|ANDNOT|NOT)\b|(?:^|\s)-\S", unquoted):
        raise ValueError("Boolean and exclusion queries need explicit arXiv fields")
    terms = re.findall(r'"[^"]+"|[^\W_]+(?:[-.\'][^\W_]+)*', query)
    keywords = [term for term in terms if term.casefold() not in _STOP_WORDS]
    return " AND ".join(f"all:{term}" for term in (keywords or terms))


class ArxivSearch:
    """
    Search arXiv for academic papers.
    No auth required. Access is rate limited; pacing here is process-local.

    Use for: finding research papers, preprints, academic work.
    """

    accepts_deadline = True
    BASE_URL = "https://export.arxiv.org/api/query"
    NS = "{http://www.w3.org/2005/Atom}"
    TOTAL = "{http://a9.com/-/spec/opensearch/1.1/}totalResults"

    def search(
        self, query: str, max_results: int = 5, *, deadline: float | None = None
    ) -> list[SearchResult]:
        """Search arXiv papers, optionally waiting until a monotonic deadline."""
        global _ARXIV_LAST_REQUEST
        try:
            search_query = _arxiv_query(query)
        except ValueError as exc:
            report(f"arXiv search skipped: {exc}")
            return []
        if not search_query:
            report("arXiv search skipped: query has no searchable terms")
            return []
        if deadline is None:
            acquired = _ARXIV_LOCK.acquire(blocking=False)
        else:
            remaining = deadline - time.monotonic()
            acquired = remaining > 0 and _ARXIV_LOCK.acquire(timeout=remaining)
        if not acquired:
            report("arXiv search skipped: another request is in progress or deadline elapsed")
            return []
        try:
            now = time.monotonic()
            delay = max(0.0, _ARXIV_INTERVAL - (now - _ARXIV_LAST_REQUEST)) if _ARXIV_LAST_REQUEST is not None else 0.0
            if delay:
                if deadline is None:
                    report("arXiv search skipped: process-local 3-second rate limit")
                    return []
                if now + delay >= deadline:
                    report("arXiv search skipped: rate limit exceeds search deadline")
                    return []
                time.sleep(delay)
            now = time.monotonic()
            remaining = deadline - now if deadline is not None else DEFAULT_ENGINE_TIMEOUT
            if remaining <= 0:
                report("arXiv search skipped: search deadline elapsed")
                return []
            _ARXIV_LAST_REQUEST = now
            params = {
                "search_query": search_query,
                "start": 0,
                "max_results": max_results,
                "sortBy": "relevance",
                "sortOrder": "descending",
            }
            trace.query_sent(search_query)
            resp = requests.get(
                self.BASE_URL,
                params=params,
                headers={"User-Agent": API_USER_AGENT, "Accept": "application/atom+xml"},
                timeout=min(DEFAULT_ENGINE_TIMEOUT, remaining),
            )
            resp.raise_for_status()

            root = ET.fromstring(resp.content)
            if root.tag != f"{self.NS}feed":
                raise ValueError("unexpected response without an Atom feed")
            entries = root.findall(f"{self.NS}entry")
            # arXiv sometimes reports matches and sends none of them.
            total = root.findtext(self.TOTAL, "").strip()
            if not entries and max_results > 0 and total.isdecimal() and int(total) > 0:
                raise ValueError(f"empty page although arXiv reports {total} matches")
            papers = []
            for entry in entries:
                if "arxiv.org/api/errors" in entry.findtext(f"{self.NS}id", ""):
                    reason = " ".join(entry.findtext(f"{self.NS}summary", "").split())
                    report(f"arXiv search error: {reason[:200] or 'error entry in the feed'}")
                else:
                    papers.append(entry)
            return _read_rows(papers, self._read)
        except Exception as e:
            report(f"arXiv search error: {e}")
            return []
        finally:
            _ARXIV_LOCK.release()

    @classmethod
    def _read(cls, entry: ET.Element) -> SearchResult:
        fields = {
            name: entry.findtext(f"{cls.NS}{name}", "").strip() for name in ("id", "title", "summary")
        }
        # Convert API URL to abstract page URL
        url = _required(fields, "id").replace("http://arxiv.org/abs/", "https://arxiv.org/abs/")
        return SearchResult(title=fields["title"], url=url, snippet=fields["summary"][:200])


# ---------------------------------------------------------------------------
# Semantic Scholar
# ---------------------------------------------------------------------------


class SemanticScholarSearch:
    """
    Search academic papers via Semantic Scholar API.
    No auth required. Covers arXiv, ACL, NeurIPS, ICML, PubMed, and more.
    Better than Google Scholar for programmatic access.

    Use for: finding citations, related work, author profiles.
    """

    BASE_URL = "https://api.semanticscholar.org/graph/v1/paper/search"

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        """Search Semantic Scholar papers."""
        try:
            params = {
                "query": query,
                "limit": max_results,
                "fields": "title,abstract,url,year,citationCount,authors",
            }
            trace.query_sent(query)
            resp = requests.get(
                self.BASE_URL,
                params=params,
                headers={"User-Agent": API_USER_AGENT, "Accept": "application/json"},
                timeout=DEFAULT_ENGINE_TIMEOUT,
            )
            resp.raise_for_status()
            data = resp.json()
            # Without matches, "data is a list of 0 papers", so a missing list is a failure:
            # https://api.semanticscholar.org/graph/v1/swagger.json (read on 2026-12-31).
            return _read_rows(_expected_list(data, "data", total="total"), self._read)
        except Exception as e:
            report(f"Semantic Scholar search error: {e}")
            return []

    @staticmethod
    def _read(paper: dict) -> SearchResult:
        url = paper.get("url") or f"https://www.semanticscholar.org/paper/{_required(paper, 'paperId')}"
        authors = ", ".join(a.get("name") or "?" for a in (paper.get("authors") or [])[:3])
        abstract = (paper.get("abstract") or "")[:150]
        snippet = (
            f"{paper.get('year', '')} | {paper.get('citationCount', 0)} citations | {authors} | {abstract}"
        )
        return SearchResult(title=paper.get("title", ""), url=url, snippet=snippet)


# ---------------------------------------------------------------------------
# Twitter / X (via ddgs site-scoped search)
# ---------------------------------------------------------------------------


class TwitterSearch:
    """
    Search Twitter/X posts via ddgs site-scoped search (site:x.com).
    No auth required. No API key. Uses the existing ddgs dependency.

    Use for: finding tweets, discussions, opinions, announcements on Twitter/X.
    """

    accepts_deadline = True

    def search(
        self, query: str, max_results: int = 5, *, deadline: float | None = None
    ) -> list[SearchResult]:
        """
        Search Twitter/X posts.

        Args:
            query: Search query
            max_results: Max results to return
            deadline: Optional ``time.monotonic()`` value. Partial hits return by then.
        """
        import re
        from ddgs import DDGS
        from .search import ENGINE_TIMEOUT, web_search

        try:
            ddgs = DDGS(timeout=ENGINE_TIMEOUT)
            site_query = f"site:x.com {query}"
            raw_results, notes = web_search(
                ddgs, site_query, max_results=max_results + 5, deadline=deadline
            )

            results = []
            for item in _read_rows(raw_results, lambda row: {**row, "href": _required(row, "href")}):
                url = item["href"]
                # Filter to actual tweet/post URLs (skip trending, help, transparency pages)
                # and take the author's handle: x.com/<handle>/status/<id>
                match = re.search(r"x\.com/(\w+)/status/\d+", url)
                if not match:
                    continue
                snippet = f"@{match.group(1)}: {item.get('body') or ''}"
                results.append(SearchResult(title=item.get("title") or "", url=url, snippet=snippet))
                if len(results) >= max_results:
                    break

            if len(results) < max_results:
                for note in notes:
                    report(note)
            return results
        except Exception as e:
            report(f"Twitter/X search error: {e}")
            return []


# ---------------------------------------------------------------------------
# SearXNG (self-hosted meta-search)
# ---------------------------------------------------------------------------


class SearXNGSearch:
    """
    Search via a self-hosted SearXNG instance.
    Queries DDG + Google + Bing + others simultaneously.

    Requires a running SearXNG instance. Set SEARXNG_URL env var or pass url param.
    Default: http://localhost:8888

    To run locally:
        docker run -d -p 8888:8080 searxng/searxng
    """

    def __init__(self, url: Optional[str] = None):
        self.url = url or os.environ.get("SEARXNG_URL", "http://localhost:8888")

    def is_available(self) -> bool:
        """Check if SearXNG instance is reachable."""
        try:
            resp = requests.get(f"{self.url}/healthz", timeout=3)
            return resp.status_code == 200
        except Exception:
            return False

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        """Search via SearXNG."""
        try:
            params = {
                "q": query,
                "format": "json",
                "categories": "general",
            }
            trace.query_sent(query)
            try:
                resp = requests.get(
                    f"{self.url}/search", params=params, timeout=DEFAULT_ENGINE_TIMEOUT
                )
                resp.raise_for_status()
            except Exception as e:
                report(f"SearXNG search error: {request_error(e)}. Check the address in SEARXNG_URL")
                return []
            data = resp.json()
            rows = _expected_list(data, "results")
            results = _read_rows(
                rows,
                lambda item: SearchResult(
                    title=item.get("title") or "", url=_required(item, "url"), snippet=item.get("content") or ""
                ),
                max_results,
            )

            log = trace.engine_log()
            engines = (row.get("engine") for row in rows if isinstance(row, dict))
            for name, count in Counter(name for name in engines if isinstance(name, str)).items():
                if name:
                    log.answered(name, count)
            silent = []
            for entry in data.get("unresponsive_engines") or []:
                name, reason = (*entry, "")[:2] if isinstance(entry, (list, tuple)) else (entry, "")
                if name:
                    log.failed(str(name), str(reason) or "failed")
                    silent.append(f"{name} ({reason})" if reason else str(name))
            if silent and len(results) < max_results:
                report(f"SearXNG got no answer from: {', '.join(sorted(silent))}")
            return results
        except Exception as e:
            report(f"SearXNG search error: {e}")
            return []


# ---------------------------------------------------------------------------
# Marginalia (independent index focused on text-heavy / non-commercial content)
# ---------------------------------------------------------------------------


class MarginaliaSearch:
    """
    Search via Marginalia's free public API.
    No auth required. The "public" API key is rate-limited but free for casual use.
    Marginalia indexes the small/old/text-heavy web missed by mainstream engines.

    Use for: long-tail content, blogs, small-site discovery, surfacing diversity.
    """

    BASE_URL = "https://api.marginalia.nu/public/search"

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        try:
            headers = antidetect.random_headers()
            headers["Accept"] = "application/json"
            trace.query_sent(query)
            resp = requests.get(
                f"{self.BASE_URL}/{requests.utils.quote(query)}",
                params={"count": max_results},
                headers=headers,
                timeout=DEFAULT_ENGINE_TIMEOUT,
            )
            resp.raise_for_status()

            def read(item: dict) -> SearchResult:
                url = _required(item, "url")
                return SearchResult(
                    title=item.get("title") or url, url=url, snippet=item.get("description") or ""
                )

            return _read_rows(_expected_list(resp.json(), "results"), read, max_results)
        except Exception as e:
            report(f"Marginalia search error: {e}")
            return []


# ---------------------------------------------------------------------------
# Wiby (small-web search engine)
# ---------------------------------------------------------------------------


class WibySearch:
    """
    Search via Wiby's free JSON API.
    No auth required. Indexes hand-curated small web pages — useful for
    finding personal sites, hobby pages, and content not optimized for SEO.

    Use for: small-web discovery, hobby/community sites, eclectic content.
    """

    BASE_URL = "https://wiby.me/json/"

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        try:
            headers = antidetect.random_headers()
            headers["Accept"] = "application/json"
            trace.query_sent(query)
            resp = requests.get(
                self.BASE_URL,
                params={"q": query},
                headers=headers,
                timeout=DEFAULT_ENGINE_TIMEOUT,
            )
            resp.raise_for_status()
            data = resp.json()
            # Wiby returns a list of {URL, Title, Snippet}
            entries = data if isinstance(data, list) else _expected_list(data, "results")

            def read(item: dict) -> SearchResult:
                url = _required(item, "URL", "url")
                return SearchResult(
                    title=item.get("Title") or item.get("title") or url,
                    url=url,
                    snippet=item.get("Snippet") or item.get("snippet") or "",
                )

            return _read_rows(entries, read, max_results)
        except Exception as e:
            report(f"Wiby search error: {e}")
            return []


# ---------------------------------------------------------------------------
# Qwant (French meta / privacy search — public JSON endpoint)
# ---------------------------------------------------------------------------


class QwantSearch:
    """
    Search via Qwant's public JSON endpoint.
    No auth. No API key. Rate-limited but free for casual use.

    Qwant's ``/v3/search/web`` returns JSON with ``data.result.items.mainline``
    grouped by type. We flatten ``type == "web"`` groups.
    """

    BASE_URL = "https://api.qwant.com/v3/search/web"

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        try:
            headers = antidetect.random_headers()
            headers["Accept"] = "application/json"
            trace.query_sent(query)
            resp = requests.get(
                self.BASE_URL,
                params={
                    "q": query,
                    "count": max_results,
                    "locale": "en_US",
                    "safesearch": 0,
                },
                headers=headers,
                timeout=DEFAULT_ENGINE_TIMEOUT,
            )
            resp.raise_for_status()
            rows: list = []
            for group in _expected_list(resp.json(), "data.result.items.mainline"):
                kind = group.get("type") if isinstance(group, dict) else None
                items = group.get("items") if kind == "web" else None
                if isinstance(items, list):
                    rows.extend(items)
                elif kind == "web" or not isinstance(kind, str):
                    rows.append(None)  # A group that cannot be read. Images and ads are left out.

            def read(item: dict) -> SearchResult:
                url = _required(item, "url")
                return SearchResult(title=item.get("title") or url, url=url, snippet=item.get("desc") or "")

            return _read_rows(rows, read, max_results)
        except Exception as e:
            report(f"Qwant search error: {e}")
            return []


# Parts of a page that asks visitors to prove they are human. Only markup counts, because
# the word "captcha" in the text may come from the query. A script's address is left out,
# because Cloudflare adds a "challenge-platform" script to ordinary pages too. Its id
# counts: Startpage's bot check (Anubis) is known by <script id="anubis_challenge">. The query
# string and fragment of an address are left out too, because they can hold the search.
def _challenge_xpath(axis: str) -> str:
    return " | ".join(
        f"{axis}{tag}[contains(translate("
        f"substring-before(concat(substring-before(concat(@{attribute}, '?'), '?'), '#'), '#'), "
        f"'ACEGHLNPT', 'aceghlnpt'), '{marker}')]"
        for tag, attribute in (
            ("form", "action"), ("form", "id"), ("iframe", "src"),
            ("div", "id"), ("div", "class"), ("input", "name"), ("script", "id"),
        )
        for marker in ("captcha", "challenge")
    )


_CHALLENGE_XPATH = _challenge_xpath("//")
_IN_CHALLENGE_XPATH = _challenge_xpath("ancestor-or-self::") + " | " + _challenge_xpath("descendant::")
_ECOSIA_RESULT_XPATH = (
    "//article[.//a[@data-test-id='result-link']] | //div[contains(@class,'result__body')]"
)
_STARTPAGE_LINK_XPATH = (
    "//a[contains(@class,'w-gl__result-url') or contains(@class,'result-link')]"
)


def _checked_page(
    engine: str, html_text: str, results: list[SearchResult], result_xpath: str
) -> list[SearchResult]:
    """Report a page from which no results were read, and say if it is a captcha page.

    ``result_xpath`` finds the engine's own result markup. If a captcha page has none, any
    links that the parser found there are not results.
    """
    from lxml import html as lxml_html

    challenge = False
    try:
        tree = lxml_html.fromstring(html_text)
        if not results or not tree.xpath(result_xpath):
            challenge = bool(tree.xpath(_CHALLENGE_XPATH))
    except Exception:
        pass
    if challenge:
        report(f"{engine} search blocked: the page is a captcha or browser check")
        return []
    if not results:
        report(
            f"{engine} answered, but no results were parsed: blocked or empty, or its layout "
            "may have changed. SuperSearch cannot tell"
        )
    return results


# ---------------------------------------------------------------------------
# Ecosia (Bing-powered, HTML-scraped)
# ---------------------------------------------------------------------------


class EcosiaSearch:
    """
    Search via Ecosia's HTML page. Backed by Bing.
    No auth, but we scrape the rendered result list with lxml.

    Only Ecosia's own result blocks count. If that markup changes, the page is reported as
    unreadable. Any other link on it could belong to a block page.
    """

    BASE_URL = "https://www.ecosia.org/search"

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        try:
            trace.query_sent(query)
            resp = requests.get(
                self.BASE_URL,
                params={"q": query},
                headers=antidetect.random_headers(),
                timeout=DEFAULT_ENGINE_TIMEOUT,
            )
            resp.raise_for_status()
            results = _parse_ecosia_html(resp.text, max_results=max_results)
            return _checked_page("Ecosia", resp.text, results, _ECOSIA_RESULT_XPATH)
        except Exception as e:
            report(f"Ecosia search error: {e}")
            return []


def _parse_ecosia_html(html_text: str, max_results: int = 5) -> list[SearchResult]:
    """Extract (title, url, snippet) triples from an Ecosia SERP.

    Factored out so tests can feed fixture HTML directly.
    """
    from lxml import html as lxml_html

    try:
        tree = lxml_html.fromstring(html_text)
    except Exception:
        return []

    results: list[SearchResult] = []
    seen: set[str] = set()
    for node in tree.xpath(_ECOSIA_RESULT_XPATH):
        if node.xpath(_IN_CHALLENGE_XPATH):
            continue
        link = node.xpath(".//a[@data-test-id='result-link'][1]")
        if not link:
            link = node.xpath(".//a[starts-with(@href,'http')][1]")
        if not link:
            continue
        url = link[0].get("href") or ""
        if not url or url in seen or url.startswith("https://www.ecosia.org"):
            continue
        title_texts = link[0].xpath(".//text()") or [link[0].text_content()]
        title = "".join(t.strip() for t in title_texts if t and t.strip()).strip()
        if not title:
            title = url
        snippet_nodes = node.xpath(
            ".//*[contains(@class,'result__description') or contains(@class,'snippet')]//text()"
        )
        snippet = " ".join(t.strip() for t in snippet_nodes if t.strip())[:300]
        seen.add(url)
        results.append(SearchResult(title=title, url=url, snippet=snippet))
        if len(results) >= max_results:
            break
    return results


# ---------------------------------------------------------------------------
# Startpage (Google-powered, HTML-scraped)
# ---------------------------------------------------------------------------


class StartpageSearch:
    """
    Search via Startpage's HTML results page. Backed by Google.
    No API key. Sends one request with the headers of a randomly chosen browser.
    Startpage often blocks that, and a block is reported, not retried.
    """

    BASE_URL = "https://www.startpage.com/do/search"

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        try:
            trace.query_sent(query)
            resp = requests.get(
                self.BASE_URL,
                params={"query": query, "cat": "web", "pl": "opensearch"},
                headers={
                    **antidetect.random_headers(),
                    "Referer": "https://www.startpage.com/",
                },
                timeout=DEFAULT_ENGINE_TIMEOUT,
            )
            resp.raise_for_status()
            results = _parse_startpage_html(resp.text, max_results=max_results)
            return _checked_page("Startpage", resp.text, results, _STARTPAGE_LINK_XPATH)
        except Exception as e:
            report(f"Startpage search error: {e}")
            return []


def _parse_startpage_html(html_text: str, max_results: int = 5) -> list[SearchResult]:
    """Extract results from a Startpage SERP. Factored out for testability."""
    from lxml import html as lxml_html

    try:
        tree = lxml_html.fromstring(html_text)
    except Exception:
        return []

    results: list[SearchResult] = []
    seen: set[str] = set()
    # Startpage wraps results in .w-gl__result or similar.
    containers = tree.xpath(
        "//div[contains(@class,'w-gl__result') or contains(@class,'result')][.//a]"
    )
    for node in containers:
        if node.xpath(_IN_CHALLENGE_XPATH):
            continue
        link = node.xpath(
            ".//a[contains(@class,'w-gl__result-url') or contains(@class,'result-link')][1]"
        )
        if not link:
            link = node.xpath(".//h3/a[1] | .//a[starts-with(@href,'http')][1]")
        if not link:
            continue
        url = link[0].get("href") or ""
        if not url or url in seen:
            continue
        if url.startswith("/"):
            continue
        title = (link[0].text_content() or "").strip() or url
        snippet_nodes = node.xpath(
            ".//*[contains(@class,'description') or contains(@class,'snippet')]//text()"
        )
        snippet = " ".join(t.strip() for t in snippet_nodes if t.strip())[:300]
        seen.add(url)
        results.append(SearchResult(title=title, url=url, snippet=snippet))
        if len(results) >= max_results:
            break
    return results


# ---------------------------------------------------------------------------
# Convenience: multi-source search
# ---------------------------------------------------------------------------


def _ext_result_adapter(inner_cls):
    """Wrap a ``sources_ext`` connector as a SuperSearch source.

    Connectors may return ``SearchResult`` objects, dictionaries, or an envelope
    containing ``results`` and an error or rate-limit flag. The adapter preserves
    structured results and reports errors or malformed data to the status collector.
    """

    error_markers = {
        "ssrn_blocked",
        "ssrn_timeout",
        "ssrn_error",
        "lexology_timeout",
        "lexology_error",
    }

    class _Adapted:
        accepts_deadline = getattr(inner_cls, "accepts_deadline", False)
        unavailable = getattr(inner_cls, "unavailable", None)
        built_in = getattr(inner_cls, "built_in", None)

        def __init__(self):
            self._inner = inner_cls()

        def search(
            self, query: str, max_results: int = 5, **options
        ) -> list[SearchResult]:
            try:
                raw = self._inner.search(query, max_results=max_results, **options)
                if isinstance(raw, dict):
                    if raw.get("error"):
                        report(f"{inner_cls.__name__} search error: {raw['error']}")
                    if raw.get("rate_limited"):
                        report(f"{inner_cls.__name__} rate limited")
                    if "results" not in raw:
                        report(f"{inner_cls.__name__} returned invalid result data")
                        return []
                    raw = raw["results"]
                if not isinstance(raw, (list, tuple)):
                    report(f"{inner_cls.__name__} returned invalid result data")
                    return []
                out: list[SearchResult] = []
                for item in raw:
                    if isinstance(item, SearchResult):
                        markers = sorted(set(item.sources or ()) & error_markers)
                        if markers:
                            for marker in markers:
                                report(
                                    f"{inner_cls.__name__} source error marker: {marker}"
                                )
                            continue
                        if len(out) < max_results:
                            out.append(item)
                        continue
                    if isinstance(item, dict) and item.get("error"):
                        report(f"{inner_cls.__name__} search error: {item['error']}")
                        continue
                    url = item.get("url") if isinstance(item, dict) else None
                    if not url:
                        report(f"{inner_cls.__name__} returned invalid result data")
                        continue
                    if len(out) < max_results:
                        out.append(
                            SearchResult(
                                title=item.get("title", "") or url,
                                url=url,
                                snippet=item.get("snippet", "") or "",
                            )
                        )
                return out
            except Exception as exc:  # noqa: BLE001 — parity with sibling sources
                report(f"{inner_cls.__name__} search error: {exc}")
                return []

    _Adapted.__name__ = f"{inner_cls.__name__}Adapter"
    return _Adapted


def source_name(name: str) -> str:
    """The registered name of a source. ``web`` is another name for ``ddg``, as the table prints it."""
    return "ddg" if name == "web" else name


def _source_map():
    """Return the canonical source name -> class mapping."""
    from .search import DuckDuckGoSearch
    from .sources_ext import (
        EurLexSource,
        LexologySource,
        SSRNSource,
        GitHubDeepSource,
        OpenCorporatesSource,
        SECEdgarSource,
    )

    return {
        "ddg": DuckDuckGoSearch,
        "hn": HackerNewsSearch,
        "github": GitHubSearch,
        "arxiv": ArxivSearch,
        "semantic_scholar": SemanticScholarSearch,
        "twitter": TwitterSearch,
        "x": TwitterSearch,
        "searxng": SearXNGSearch,
        "marginalia": MarginaliaSearch,
        "wiby": WibySearch,
        "qwant": QwantSearch,
        "ecosia": EcosiaSearch,
        "startpage": StartpageSearch,
        # v0.10 round-3 connectors (reach-gap closers)
        "eurlex": _ext_result_adapter(EurLexSource),
        "lexology": _ext_result_adapter(LexologySource),
        "ssrn": _ext_result_adapter(SSRNSource),
        "github_deep": _ext_result_adapter(GitHubDeepSource),
        "opencorp": _ext_result_adapter(OpenCorporatesSource),
        "edgar": _ext_result_adapter(SECEdgarSource),
        "github-issues": GitHubIssuesSearch,
    }


def _run_one_source(
    source_name: str,
    cls,
    query: str,
    max_per_source: int,
    jitter_max: float = 0.0,
    deadline: float | None = None,
) -> tuple[list, list[str]]:
    """Instantiate a source and run search. Swallow exceptions — they must not
    kill sibling sources in the parallel pool.

    ``jitter_max`` adds a random delay (0..jitter_max seconds) before the
    request to desynchronize parallel engine hits. Default 0 keeps tests
    deterministic; ``search_all`` opts in.
    """
    with capture_diagnostics() as diagnostics:
        if reason := getattr(cls, "unavailable", None):
            report(f"{source_name} is unavailable: {reason}")
            built_in = getattr(cls, "built_in", None)
            results = built_in(query, max_per_source) if built_in else []
            if results:
                report("These results come from a built-in list, not from a search.")
            return results, diagnostics
        try:
            if jitter_max > 0:
                antidetect.jitter(0.0, jitter_max)
            searcher = cls()
            if deadline is not None and getattr(searcher, "accepts_deadline", False):
                results = searcher.search(query, max_results=max_per_source, deadline=deadline) or []
            else:
                results = searcher.search(query, max_results=max_per_source) or []

            # Count usable hits before deduplication, while diagnostics still
            # belong to this source. One malformed URL must not break the merge.
            valid = [hit for hit in results if _is_web_url(getattr(hit, "url", None))]
            skipped = len(results) - len(valid)
            if skipped:
                report(f"Skipped {skipped} result(s) without an absolute HTTP(S) URL")
            results = valid
        except Exception as e:
            report(f"Error from {source_name}: {e}")
            results = []
    return results, diagnostics


def _apply_rerank(query: str, results: list) -> list:
    """Re-rank ``results`` via :class:`LocalReranker`, setting ``SearchResult.score``.

    Returns the results ordered by descending composite relevance score, with
    each result's ``.score`` populated. The reranker uses local Ollama
    embeddings for the semantic signal; without Ollama it degrades to freshness
    + domain-authority scoring. Never raises — on any failure the input list is
    returned unchanged (scores left as ``None``).
    """
    if not results:
        return results
    try:
        from .rerank import LocalReranker

        ranked = LocalReranker().rerank(query, results)
    except Exception as e:
        report(f"Rerank failed, returning unranked results: {e}")
        return results
    out: list = []
    for r, score in ranked:
        try:
            r.score = score
        except Exception:
            pass
        out.append(r)
    return out


def search_all(
    query: str,
    sources: list[str] = None,
    max_per_source: int = 3,
    parallel: bool = True,
    overall_timeout: float = DEFAULT_PARALLEL_TIMEOUT,
    jitter_max: float = 0.0,
    rerank: bool = False,
    diagnostics: list[str] | None = None,
    source_statuses: list[dict] | None = None,
) -> list[SearchResult]:
    """
    Search multiple sources and return combined results.

    Args:
        query: Search query
        sources: List of source names. Defaults to ['ddg', 'hn', 'github', 'twitter']
        max_per_source: Max results per source
        parallel: Run sources concurrently on daemon threads (default True).
            Set False only for deterministic tests.
        overall_timeout: Max wall-clock seconds to wait for ALL sources combined.
            Sources that miss this deadline are skipped; others still return.
        jitter_max: Max random delay (seconds) before each engine call. 0 = no jitter.
        rerank: When True, re-rank the combined results with the local embedding
            re-ranker and populate each ``SearchResult.score``; results come back
            ordered by descending relevance. Default False keeps the output
            byte-identical to prior behaviour (retrieval order, ``score=None``).
            Requires Ollama for the semantic signal; degrades gracefully without.
        diagnostics: Optional caller-owned list populated with source failures
            and timeouts. Normal empty-result searches leave it unchanged.
        source_statuses: Optional caller-owned list populated with one structured
            completion record per requested source. This is the stable seam used
            by the Product V1 receipt; existing callers can ignore it.

    Returns:
        Combined list of SearchResult objects, deduped by URL with provenance
        (each result carries `sources=[engine_names_that_returned_it]`) and
        snippet stitching across engines. With ``rerank=True`` the list is
        ordered by descending ``.score``.
    """
    if sources is None:
        sources = ["ddg", "hn", "github", "twitter"]

    sources = list(dict.fromkeys(source_name(name) for name in sources))
    requested_sources = list(sources)
    smap = _source_map()
    jobs = [(name, smap[name]) for name in sources if name in smap]
    status_by_name: dict[str, dict] = {
        name: {
            "name": name,
            "status": "unsupported",
            "result_count": 0,
            "diagnostics": ["source name is not registered"],
        }
        for name in requested_sources
        if name not in smap
    }

    def _record_status(
        name: str, results: list, messages: list[str], traced: trace.SourceTrace
    ) -> None:
        said = _quote_messages(traced, bool(results))
        if messages:
            status = "degraded" if results else "failed"
        elif said and not results:  # A refusal or a remark, cannot tell.
            status = "failed"  # ``degraded`` always has results. The comparison tools check it.
            for line in said:
                report(f"{name}: {line}")
        else:
            status = "completed"
        if diagnostics is not None:
            # A note next to results is not a failure, so it is only in the receipt.
            problems = messages if results else [*messages, *said]
            diagnostics.extend(f"{name}: {message}" for message in problems)
        status_by_name[name] = {
            "name": name,
            "status": status,
            "result_count": len(results),
            "diagnostics": [*messages, *said],
            **traced.fields(),
        }

    def _publish_statuses() -> None:
        if source_statuses is not None:
            source_statuses.extend(
                status_by_name[name]
                for name in requested_sources
                if name in status_by_name
            )

    if not parallel:
        by_source: dict = {}
        for name, cls in jobs:
            with trace.capture_trace() as traced:
                results, messages = _run_one_source(
                    name, cls, query, max_per_source, jitter_max
                )
            by_source[name] = results
            _record_status(name, results, messages, traced)
        merged = _merge_with_provenance(by_source)
        _publish_statuses()
        return _apply_rerank(query, merged) if rerank else merged

    # Run each source on its own DAEMON thread and collect results through a
    # queue under one hard wall-clock deadline. Daemon threads are the key
    # property: a source that hangs (e.g. a stuck network socket that outlives
    # its own per-request timeout) is abandoned at the deadline and can neither
    # stall this call nor block interpreter exit. A ThreadPoolExecutor cannot
    # give this guarantee — its worker threads are non-daemon and are joined by
    # an atexit handler, so a truly-hung source would hang the whole process.
    # Web sources are the exception: Python's exit waits for their requests, which
    # end just after the deadline. See ``exit_guard``.
    by_source: dict = {}
    result_q: "_queue.Queue[tuple[str, list, list[str]]]" = _queue.Queue()

    deadline = time.monotonic() + overall_timeout
    # Kept here, so that a source that misses the deadline still shows what it did.
    traces = {name: trace.SourceTrace() for name, _cls in jobs}

    def _worker(name: str, cls) -> None:
        try:
            with trace.capture_trace(traces[name]):
                res, messages = _run_one_source(
                    name, cls, query, max_per_source, jitter_max, deadline
                )
        except Exception as e:  # defensive: _run_one_source already swallows
            message = f"Error from {name}: {e}"
            report(message)
            res = []
            messages = [message]
        result_q.put((name, res or [], messages))

    for name, cls in jobs:
        threading.Thread(
            target=_worker, args=(name, cls), name=f"supersearch-{name}", daemon=True
        ).start()

    for _ in range(len(jobs)):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            name, res, messages = result_q.get(timeout=remaining)
            by_source[name] = res
            _record_status(name, res, messages, traces[name])
        except _queue.Empty:
            break

    if len(by_source) < len(jobs):
        missing = [name for name, _cls in jobs if name not in by_source]
        message = (
            f"Parallel source timeout after {overall_timeout}s; "
            f"skipped slow sources: {', '.join(missing)}"
        )
        report(message)
        if diagnostics is not None:
            diagnostics.append(message)
        for name in missing:
            status_by_name[name] = {
                "name": name,
                "status": "timed_out",
                "result_count": 0,
                "diagnostics": [
                    f"missed the {overall_timeout:g}s overall search deadline"
                ],
                **traces[name].fields(),
            }

    # Re-key in caller's source order so output ordering is deterministic.
    ordered = {name: by_source.get(name, []) for name, _cls in jobs}
    merged = _merge_with_provenance(ordered)
    _publish_statuses()
    return _apply_rerank(query, merged) if rerank else merged


def _dedupe_by_url(results: list) -> list:
    """Flat-list URL dedup. Kept for backwards compatibility / external callers.

    For provenance-aware merging across engines, prefer ``_merge_with_provenance``.
    """
    seen = set()
    out = []
    for r in results:
        url = getattr(r, "url", None)
        if not url or url in seen:
            continue
        seen.add(url)
        out.append(r)
    return out


def _merge_with_provenance(by_source: dict) -> list:
    """Merge per-engine result lists, deduping by URL.

    For each unique URL, the merged result records every engine that returned
    it (``result.sources``) and stitches together unique snippets from each
    engine (joined by ``" | "``). Preserves the iteration order of ``by_source``
    — callers should pass an ordered dict if they care about output ordering.
    """
    seen: dict = {}
    order: list = []
    for source_name, results in by_source.items():
        for r in results or []:
            url = getattr(r, "url", None)
            if not url:
                continue
            if url not in seen:
                merged = SearchResult(
                    title=r.title,
                    url=r.url,
                    snippet=r.snippet,
                    raw_content=getattr(r, "raw_content", None),
                    sources=[source_name],
                )
                seen[url] = merged
                order.append(url)
            else:
                existing = seen[url]
                if source_name not in existing.sources:
                    existing.sources.append(source_name)
                new_snip = (r.snippet or "").strip()
                if new_snip and new_snip not in (existing.snippet or ""):
                    existing.snippet = (
                        f"{existing.snippet} | {new_snip}"
                        if existing.snippet
                        else new_snip
                    )
    return [seen[u] for u in order]
