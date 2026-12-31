"""Multi-engine search for SuperSearch via ddgs metasearch."""

import copy
from dataclasses import dataclass, asdict, field
from functools import partial
import threading
import time
from typing import Any, Optional, TypeGuard
from urllib.parse import urlsplit
from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from . import cache as _cache
from . import antidetect
from . import exit_guard
from . import public_http
from . import trace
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
    """The HTTP client inside ddgs's own. It logs each response for engine ``name``.

    With an ``end``, every request is over by then.
    """

    def __init__(
        self, client: Any, end: float | None, timeout: float | None, log: trace.EngineLog, name: str
    ) -> None:
        self._client = client
        self._end = end
        self._timeout = timeout
        self._log = log
        self._name = name
        self.calls = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def request(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        exit_guard.check()
        if self._end is not None:
            remaining = self._end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("request timed out")
            timeout = kwargs.get("timeout") or self._timeout
            if timeout is None or remaining < timeout:
                kwargs["timeout"] = remaining
        try:
            response = self._client.request(*args, **kwargs)
        except Exception as exc:
            # ddgs 9.1 and 9.2 hide this error and carry on with a made-up HTTP 500.
            self._log.failed(self._name, exc)
            raise
        self._log.responded(self._name, getattr(response, "status_code", None))
        return response


def _engine_name(engine: Any) -> str:
    # ddgs 9.1.0 to 9.2.3 engines have no name.
    return getattr(engine, "name", None) or type(engine).__name__.lower()


def _watched(
    owner: Any, end: float | None, timeout: float | None, log: trace.EngineLog, name: str
) -> Any:
    """Copy a ddgs object so that its requests are logged, and over by ``end`` if given.

    The original is left alone, because other searches may be using it. Its HTTP client
    is private to ddgs. If it is not where every release so far has it, the object is
    returned as it is: its requests keep their own timeout and their statuses stay unknown.
    """
    if hasattr(owner, "http_client"):
        owner = copy.copy(owner)
        owner.http_client = _watched(owner.http_client, end, timeout, log, name)
    elif hasattr(owner, "client"):
        owner = copy.copy(owner)
        owner.client = client = _TimedClient(owner.client, end, timeout, log, name)
        if send := getattr(owner, "request", None):

            def request(*args: Any, **kwargs: Any) -> Any:
                calls = client.calls
                response = send(*args, **kwargs)
                if client.calls == calls:  # It used some other client. Log what came back.
                    log.responded(name, getattr(response, "status_code", None))
                return response

            owner.request = request
    return owner


def _logged_engine(
    engine: Any, end: float | None, timeout: float | None, log: trace.EngineLog
) -> Any:
    """Copy one engine so that its requests and its answer end up in ``log``.

    An engine that does not allow this is returned as it is, and the log says so.
    """
    name = _engine_name(engine)

    def search(*args: Any, **kwargs: Any) -> Any:
        log.asked(name)
        try:
            hits = ask(*args, **kwargs)
            if hits is not None and not isinstance(hits, list):
                hits = list(hits)
        except BaseException as exc:
            log.failed(name, exc)
            raise
        log.answered(name, len(hits or []))
        return hits

    try:
        watched = copy.copy(_watched(engine, end, timeout, log, name))
        ask = watched.search
        watched.search = search
    except Exception:  # A ddgs release with other internals must not cost the results.
        log.not_seen(name)
        return engine
    return watched


class _Turns:
    """Let ddgs ask its engines in order without a silent one using up the search.

    Each engine runs on its own daemon thread and gets a share of the time left.
    When its turn ends, ddgs moves on, but the engine is still listened to and
    ``finish`` adds its late hits. If no turn runs out, ddgs behaves as usual.
    Every request ends just after the deadline, so no engine thread outlives it by long.
    """

    def __init__(
        self, deadline: float, max_results: int, timeout: float | None, log: trace.EngineLog
    ) -> None:
        self.deadline = deadline
        self._log = log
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
        wrapped = []
        for engine in engines:
            end = self.deadline + REQUEST_GRACE
            logged = _logged_engine(engine, end, self._timeout, self._log)
            try:
                turn = copy.copy(engine)
                turn.search = partial(self._ask, logged)
            except Exception:  # It takes no turns, but it can still be asked.
                self._log.not_seen(_engine_name(engine))
                turn = engine
            wrapped.append(turn)
        return wrapped

    def _late_hits_suffice(self) -> bool:
        return bool(self._late) and len(self._found) >= self.max_results

    def _ask(self, engine: Any, *args: Any, **kwargs: Any) -> list[Any]:
        name = _engine_name(engine)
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
                self._log.not_asked(name)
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

    ``deadline`` is a ``time.monotonic()`` value. Without one, ddgs keeps its own
    timing. Returns the hits, and notes naming the engines that refused, failed, never
    answered or were not asked for lack of time. Callers report the notes if they are
    short of results. Without any hits, the notes or the error also say what each
    engine did, because ddgs says "No results found." either way.
    """
    log = trace.engine_log()
    trace.query_sent(query)
    try:
        rows, notes = _web_search(ddgs, query, max_results, deadline, log, options)
    except Exception as exc:
        explanation = log.explain_no_results()
        if "No results found" not in str(exc):
            if not log.rows():  # It failed before any engine was asked.
                trace.query_sent(None)
                raise
            explanation = f"{exc}. {explanation}"
        raise DDGSException(explanation) from exc
    if rows:
        return rows, [*notes, *log.explain_short_results(silent=deadline is None)]
    # The notes already name engines that were silent or never asked.
    if (
        not notes or any(row["outcome"] not in ("no_answer", "not_asked") for row in log.rows())
    ):
        notes = [*notes, log.explain_no_results()]
    return rows, notes


def _web_search(
    ddgs: Any,
    query: str,
    max_results: int,
    deadline: float | None,
    log: trace.EngineLog,
    options: dict[str, Any],
) -> tuple[list[dict], list[str]]:
    get_engines = getattr(ddgs, "_get_engines", None)
    if get_engines is None:
        # ddgs 9.0 asks one engine, on this thread, so there are no turns to share.
        end = None if deadline is None else deadline + REQUEST_GRACE
        engines = getattr(ddgs, "_engines", None)
        try:
            ddgs = _watched(ddgs, end, ENGINE_TIMEOUT, log, "ddgs")
            if engines:
                ddgs = copy.copy(ddgs)
                ddgs._engines = {
                    "text": [_logged_engine(e, end, ENGINE_TIMEOUT, log) for e in engines["text"]]
                }
        except Exception:
            log.not_seen("ddgs")
        rows = list(ddgs.text(query, max_results=max_results, **options))
        if not engines:  # Nothing else saw how many results the answer held.
            log.answered("ddgs", len(rows))
        return rows, []

    # A limit of 0 means no limit to ddgs, so there is no telling when hits suffice.
    turns = None
    if deadline is not None and max_results > 0:
        turns = _Turns(deadline, max_results, getattr(ddgs, "_timeout", None), log)

    def engines_to_ask(*args: Any, **kwargs: Any) -> Any:
        found = get_engines(*args, **kwargs)
        if not isinstance(found, list):
            log.not_seen("ddgs")
            return found
        if turns:
            return turns.wrap(found)
        return [_logged_engine(engine, None, None, log) for engine in found]

    try:
        watched = copy.copy(ddgs)
        watched._get_engines = engines_to_ask
        ddgs = watched
    except Exception:
        log.not_seen("ddgs")
    if turns is None:
        return list(ddgs.text(query, max_results=max_results, **options)), []
    error: DDGSException | None = None
    rows = []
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
        # Entries under older keys lack the cap, or may be short because an engine refused.
        # They are left to expire.
        cache_key = f"ddgs:{self.backend}:limit={max_results}:whole"
        use_cache = self.use_cache and _cache.enabled
        if use_cache:
            cached, cached_at = _cache.get_entry(
                cache_key, query, ttl_seconds=self.cache_ttl
            ) or (None, 0.0)
            if isinstance(cached, list) and cached and all(
                isinstance(item, dict) and _is_web_url(item.get("url"))
                for item in cached
            ):
                try:
                    hits = [SearchResult(**item) for item in cached[:max_results]]
                    trace.cache_hit(cached_at)
                    return hits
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
            if use_cache and search_results and not skipped and not partial_hits:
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
            response = public_http.get(url, timeout=timeout, headers=headers)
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
