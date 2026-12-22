"""Multi-engine search for SuperSearch via ddgs metasearch."""

import copy
from dataclasses import dataclass, asdict, field
from functools import partial
import threading
import time
from typing import Any, Optional, TypeGuard
from urllib.parse import urlsplit
import requests
from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from . import cache as _cache
from . import antidetect
from . import exit_guard
from .diagnostics import report

# Per-request socket timeout for ddgs-backed engines. ddgs asks engines one after
# another, so this does not bound a whole search. ``web_search`` does that.
ENGINE_TIMEOUT = 10

# Shortest turn an engine gets in ``web_search``. Healthy engines answer in under
# a second, so a short deadline must not end their turns early.
MIN_TURN = 1.0

# How long after the caller's deadline ``web_search`` lets a request run. It outlasts the
# last moment an answer is listened for, so a request cut off here is one nobody awaits.
REQUEST_GRACE = 0.1


@dataclass
class SearchResult:
    """Structured search result.

    ``sources`` records which engines surfaced this URL — populated by
    ``sources._merge_with_provenance``. Empty when a single engine returned it.
    """

    title: str
    url: str
    snippet: str
    raw_content: Optional[str] = None  # Fetched page content
    sources: list[str] = field(default_factory=list)
    query_variant: str = ""  # Expansion variant that surfaced this URL (first-seen)
    score: Optional[float] = (
        None  # Composite relevance score; set by search_all(rerank=True)
    )


def _is_web_url(url: object) -> TypeGuard[str]:
    if not isinstance(url, str) or any(character.isspace() for character in url):
        return False
    try:
        parsed = urlsplit(url)
        return parsed.scheme in {"http", "https"} and bool(parsed.hostname)
    except ValueError:
        return False


def _href(hit: Any) -> str | None:
    return hit.get("href") if isinstance(hit, dict) else getattr(hit, "href", None)


class _TimedClient:
    """The HTTP client inside ddgs's own, with every request over by ``end``."""

    def __init__(self, client: Any, end: float, timeout: float | None) -> None:
        self._client = client
        self._end = end
        self._timeout = timeout

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def request(self, *args: Any, **kwargs: Any) -> Any:
        exit_guard.check()
        remaining = self._end - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("request timed out")
        timeout = kwargs.get("timeout") or self._timeout
        if timeout is None or remaining < timeout:
            kwargs["timeout"] = remaining
        return self._client.request(*args, **kwargs)


def _timed(owner: Any, end: float, timeout: float | None) -> Any:
    """Copy a ddgs object so that its requests are over by ``end``.

    Its HTTP client is private to ddgs. If it is not where every release so far has it,
    the object is returned as it is, and its requests keep their own timeout.
    """
    if hasattr(owner, "http_client"):
        owner = copy.copy(owner)
        owner.http_client = _timed(owner.http_client, end, timeout)
    elif hasattr(owner, "client"):
        owner = copy.copy(owner)
        owner.client = _TimedClient(owner.client, end, timeout)
    return owner


class _Turns:
    """Let ddgs ask its engines in order without a silent one using up the search.

    Each engine runs on its own daemon thread and gets a share of the time left.
    When its turn ends, ddgs moves on, but the engine is still listened to and
    ``finish`` adds its late hits. If no turn runs out, ddgs behaves as usual.
    Every request ends just after the deadline, so no engine thread outlives it by long.
    """

    def __init__(self, deadline: float, max_results: int, timeout: float | None) -> None:
        self.deadline = deadline
        self._timeout = timeout
        # Leave time to hand partial hits over before the collector stops waiting.
        self.cutoff = deadline - min(0.5, max(0.0, deadline - time.monotonic()) / 10)
        self.max_results = max_results
        self._no_answer: list[str] = []  # Asked, and silent so far.
        self._not_asked: list[str] = []  # Time ran out before their turn.
        self._left = 1
        self._running = 0
        self._found: set[str | None] = set()
        self._late: list[Any] = []
        self._late_error: Exception | None = None
        self._changed = threading.Condition()

    def wrap(self, engines: list[Any]) -> list[Any]:
        self._left = len(engines)
        wrapped = [copy.copy(engine) for engine in engines]
        for turn, engine in zip(wrapped, engines):
            engine = _timed(engine, self.deadline + REQUEST_GRACE, self._timeout)
            turn.search = partial(self._ask, engine)
        return wrapped

    def _late_hits_suffice(self) -> bool:
        return bool(self._late) and len(self._found) >= self.max_results

    def _ask(self, engine: Any, *args: Any, **kwargs: Any) -> list[Any]:
        # ddgs 9.1.0 to 9.2.3 engines have no name.
        name = getattr(engine, "name", None) or type(engine).__name__.lower()
        answer: list[tuple[list[Any], Exception | None]] = []
        turn_over = False

        def run() -> None:
            hits: list[Any] = []
            urls: set[str | None] = set()
            error: Exception | None = None
            try:
                with exit_guard.hold():
                    hits = engine.search(*args, **kwargs) or []
                urls = {_href(hit) for hit in hits}
            except Exception as exc:
                error = exc
            except BaseException as exc:  # A Rust panic in primp is not an Exception.
                error = RuntimeError(f"{type(exc).__name__}: {exc}")
            with self._changed:
                self._running -= 1
                if not isinstance(error, TimeoutException):
                    self._no_answer.remove(name)
                self._found |= urls
                if turn_over:
                    self._late.extend(hits)
                    self._late_error = error or self._late_error
                else:
                    answer.append((hits, error))
                self._changed.notify_all()

        with self._changed:
            if self._late_hits_suffice():
                return []
            remaining = self.cutoff - time.monotonic()
            turn = min(remaining, max(MIN_TURN, remaining / max(1, self._left)))
            self._left -= 1
            if turn <= 0:  # Send nothing once the caller's time is up.
                self._not_asked.append(name)
                return []
            self._no_answer.append(name)
            self._running += 1
            thread = threading.Thread(target=run, name=f"supersearch-ddgs-{name}", daemon=True)
            try:
                exit_guard.start(thread)
                started = True
            except RuntimeError:  # The process has no thread to spare, or is exiting.
                started = False
        if not started:
            run()  # Ask on this thread, as plain ddgs does. The turn cannot be cut short.
        with self._changed:
            self._changed.wait_for(lambda: answer or self._late_hits_suffice(), timeout=turn)
            turn_over = True
        hits, error = answer[0] if answer else ([], None)
        if error:
            raise error
        return hits

    def finish(self, rows: list[dict], error: Exception | None) -> tuple[list[dict], list[str]]:
        """Add late hits to what ddgs returned, waiting if hits are still missing."""
        with self._changed:
            while True:
                seen = {_href(row) for row in rows}
                for hit in self._late:
                    if _href(hit) not in seen:
                        seen.add(_href(hit))
                        rows.append(hit if isinstance(hit, dict) else vars(hit))
                self._late = []
                # With no hits to hand over, listen until just past the deadline. The
                # collector has then recorded this source as timed out.
                until = self.cutoff if rows else self.deadline + 0.05
                remaining = until - time.monotonic()
                if len(rows) >= self.max_results or not self._running or remaining <= 0:
                    break
                self._changed.wait(remaining)
            # ddgs shuffles its engines, so sort the names to keep receipts comparable.
            notes = [
                f"{label}: {', '.join(sorted(names))}"
                for label, names in (
                    ("DDGS got no answer from", self._no_answer),
                    ("DDGS ran out of time before asking", self._not_asked),
                )
                if names
            ]
            if error and not rows and not notes:
                raise self._late_error or error
            return rows[: self.max_results], notes


@exit_guard.hold()
def web_search(
    ddgs: Any, query: str, *, max_results: int, deadline: float | None, **options: Any
) -> tuple[list[dict], list[str]]:
    """Run one ddgs text search and keep its hits if engines stall.

    ``deadline`` is a ``time.monotonic()`` value. Without one, this is a plain
    ``ddgs.text`` call. Returns the hits, and notes naming the engines that were
    asked but never answered and those there was no time to ask. Callers report
    the notes if they are short of results.
    """
    get_engines = getattr(ddgs, "_get_engines", None)
    if deadline is not None and get_engines is None:
        # ddgs 9.0 asks one engine, on this thread, so there are no turns to share.
        end = deadline + REQUEST_GRACE
        engines = getattr(ddgs, "_engines", None)
        ddgs = _timed(ddgs, end, ENGINE_TIMEOUT)
        if engines:
            ddgs = copy.copy(ddgs)
            ddgs._engines = {"text": [_timed(e, end, ENGINE_TIMEOUT) for e in engines["text"]]}
    # A limit of 0 means no limit to ddgs.
    if deadline is None or get_engines is None or max_results < 1:
        return list(ddgs.text(query, max_results=max_results, **options)), []
    turns = _Turns(deadline, max_results, getattr(ddgs, "_timeout", None))
    ddgs = copy.copy(ddgs)
    ddgs._get_engines = lambda *args, **kwargs: turns.wrap(get_engines(*args, **kwargs))
    rows: list[dict] = []
    error: DDGSException | None = None
    try:
        rows = list(ddgs.text(query, max_results=max_results, **options))
    except DDGSException as exc:
        error = exc
    return turns.finish(rows, error)


class DuckDuckGoSearch:
    """Search via ddgs metasearch (Brave, DDG, Bing, Yahoo, Mojeek, Yandex)."""

    accepts_deadline = True

    def __init__(
        self, backend: str = "auto", use_cache: bool = True, cache_ttl: int = 24 * 3600
    ):
        self.ddgs = DDGS(timeout=ENGINE_TIMEOUT)
        self.backend = backend
        self.use_cache = use_cache
        self.cache_ttl = cache_ttl

    def search(
        self, query: str, max_results: int = 3, *, deadline: float | None = None
    ) -> list[SearchResult]:
        """
        Search across multiple engines via ddgs.

        Args:
            query: Search query string
            max_results: Maximum number of results to return
            deadline: Optional ``time.monotonic()`` value. Partial hits return by then.

        Returns:
            List of SearchResult objects
        """
        # A short scouting pass must not serve as a deeper lookup's cache.
        # Older entries lack the requested cap, so they are left to expire.
        cache_key = f"ddgs:{self.backend}:limit={max_results}"
        if self.use_cache:
            cached = _cache.get(cache_key, query, ttl_seconds=self.cache_ttl)
            if isinstance(cached, list) and cached and all(
                isinstance(item, dict) and _is_web_url(item.get("url"))
                for item in cached
            ):
                try:
                    return [SearchResult(**item) for item in cached[:max_results]]
                except TypeError:
                    pass

        try:
            results, notes = web_search(
                self.ddgs,
                query,
                max_results=max_results,
                deadline=deadline,
                backend=self.backend,
            )
            search_results = []
            skipped = 0
            for result in results:
                url = result.get("href")
                if not _is_web_url(url):
                    skipped += 1
                    continue
                search_results.append(
                    SearchResult(
                        title=result.get("title", ""),
                        url=url,
                        snippet=result.get("body", ""),
                    )
                )

            if skipped:
                report(f"DDGS skipped {skipped} result(s) without an absolute HTTP(S) URL")
            partial_hits = bool(notes) and len(search_results) < max_results
            if partial_hits:
                for note in notes:
                    report(note)
            # Do not cache a partial answer: a repeat would report it as complete.
            if self.use_cache and search_results and not skipped and not partial_hits:
                _cache.put(
                    cache_key,
                    query,
                    [asdict(r) for r in search_results],
                )
            return search_results
        except Exception as e:
            report(f"Error searching: {e}")
            return []

    def fetch_content(
        self, url: str, timeout: int = 10, max_chars: int = 8000
    ) -> Optional[str]:
        """
        Fetch a URL and extract clean text via lxml. No LLM, no tokens.

        Args:
            url: URL to fetch
            timeout: Request timeout in seconds
            max_chars: Max characters to return

        Returns:
            Clean page text, or None if fetch failed
        """
        try:
            headers = antidetect.random_headers()
            response = requests.get(url, timeout=timeout, headers=headers)
            response.raise_for_status()

            from lxml import html as lxml_html

            tree = lxml_html.fromstring(response.text)
            # Kill noise elements
            for tag in tree.xpath(
                "//script|//style|//nav|//footer|//header|//aside|//noscript|//iframe"
            ):
                tag.getparent().remove(tag)
            text = tree.text_content()
            # Collapse whitespace
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            clean = "\n".join(lines)
            return clean[:max_chars] if clean else None
        except Exception as e:
            report(f"Error fetching {url}: {e}")
            return None
