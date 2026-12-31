"""Tests for DuckDuckGoSearch + fetch_content."""

from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
import json
import runpy
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

import pytest

from supersearch import fanout_search, search as search_module
from supersearch.diagnostics import capture_diagnostics
from supersearch.search import DuckDuckGoSearch, SearchResult
from supersearch.sources_ext import ssrn_lexology_source


def _mk_ddg_result(title, url, body):
    return {"title": title, "href": url, "body": body}


def test_search_returns_structured_results(tmp_cache_dir):
    mock_ddgs = MagicMock()
    mock_ddgs.text.return_value = iter([
        _mk_ddg_result("t1", "https://a.example", "b1"),
        _mk_ddg_result("t2", "https://b.example", "b2"),
    ])
    s = DuckDuckGoSearch(use_cache=False)
    s.ddgs = mock_ddgs
    results = s.search("hello", max_results=5)
    assert len(results) == 2
    assert isinstance(results[0], SearchResult)
    assert results[0].title == "t1"
    assert results[0].url == "https://a.example"
    assert results[0].snippet == "b1"


def test_search_returns_empty_on_exception(tmp_cache_dir):
    mock_ddgs = MagicMock()
    mock_ddgs.text.side_effect = RuntimeError("down")
    s = DuckDuckGoSearch(use_cache=False)
    s.ddgs = mock_ddgs
    assert s.search("anything") == []


def test_search_writes_and_reads_cache(tmp_cache_dir, monkeypatch):
    from supersearch import cache as _cache

    monkeypatch.setattr(_cache, "DEFAULT_CACHE_DIR", tmp_cache_dir)

    call_count = {"n": 0}

    def fake_text(q, max_results, backend):
        call_count["n"] += 1
        return iter([_mk_ddg_result("t", "https://x.example", "b")])

    s = DuckDuckGoSearch(use_cache=True)
    s.ddgs.text = fake_text  # type: ignore[assignment]

    first = s.search("my query", max_results=3)
    second = s.search("my query", max_results=3)

    assert call_count["n"] == 1  # second call served from cache
    assert [r.url for r in first] == [r.url for r in second]
    assert first[0].title == "t"


def test_search_cache_keeps_scouting_and_deep_result_limits_separate(
    tmp_cache_dir, monkeypatch
):
    from supersearch import cache

    monkeypatch.setattr(cache, "DEFAULT_CACHE_DIR", tmp_cache_dir)
    query = "agent skill registries"
    assert cache.put(
        "ddgs:auto", query, [{"title": "old", "url": "https://old.example", "snippet": ""}]
    )
    requested_limits = []

    def fake_text(query, max_results, backend):
        requested_limits.append(max_results)
        return [
            _mk_ddg_result(f"Result {index}", f"https://example.org/{index}", "evidence")
            for index in range(max_results)
        ]

    searcher = DuckDuckGoSearch()
    searcher.ddgs.text = fake_text

    assert len(searcher.search(query, max_results=1)) == 1
    deep = searcher.search(query, max_results=5)
    assert len(deep) == 5
    assert searcher.search(query, max_results=5) == deep
    assert searcher.search(query, max_results=1) == deep[:1]
    assert requested_limits == [1, 5]


def test_search_no_cache_flag_bypasses_cache(tmp_cache_dir, monkeypatch):
    from supersearch import cache as _cache

    monkeypatch.setattr(_cache, "DEFAULT_CACHE_DIR", tmp_cache_dir)

    call_count = {"n": 0}

    def fake_text(q, max_results, backend):
        call_count["n"] += 1
        return iter([_mk_ddg_result("t", "https://x.example", "b")])

    s = DuckDuckGoSearch(use_cache=False)
    s.ddgs.text = fake_text  # type: ignore[assignment]

    s.search("q", max_results=3)
    s.search("q", max_results=3)
    assert call_count["n"] == 2  # no caching


def test_fetch_content_strips_scripts_and_styles():
    html = b"""
    <html><head><title>t</title><style>body{}</style></head>
    <body>
      <script>evil();</script>
      <nav>nav</nav>
      <p>Real content here.</p>
      <footer>footer</footer>
    </body></html>
    """
    mock_resp = MagicMock(text=html.decode(), status_code=200)
    mock_resp.raise_for_status = MagicMock()

    s = DuckDuckGoSearch(use_cache=False)
    with patch("supersearch.search.public_http.get", return_value=mock_resp):
        text = s.fetch_content("https://x.example")
    assert "Real content here." in text
    assert "evil" not in text
    assert "nav" not in text
    assert "footer" not in text


def test_fetch_content_returns_none_on_exception():
    s = DuckDuckGoSearch(use_cache=False)
    with patch("supersearch.search.public_http.get", side_effect=RuntimeError("x")):
        assert s.fetch_content("https://x.example") is None


def test_fetch_content_respects_max_chars():
    big = "<html><body>" + ("x" * 50000) + "</body></html>"
    mock_resp = MagicMock(text=big, status_code=200)
    mock_resp.raise_for_status = MagicMock()
    s = DuckDuckGoSearch(use_cache=False)
    with patch("supersearch.search.public_http.get", return_value=mock_resp):
        text = s.fetch_content("https://x.example", max_chars=100)
    assert text is not None
    assert len(text) <= 100


# --- Engine stalls under the caller's deadline ---------------------------------
# Offline, at a tenth of the real timings: 1.2 s deadline, 1 s socket timeout, and
# the engine latencies seen live. ddgs asks two engines at once, so nothing here
# depends on which of two overlapping engines answers first.

STALL = float("inf")  # Sends nothing until its socket times out.
HANG = None  # Sends nothing, and its socket timeout never fires.
LATENCY = {
    "wikipedia": 0.03, "grokipedia": 0.03, "mojeek": 0.05, "brave": 0.04,
    "startpage": 0.05, "duckduckgo": 0.04, "yahoo": 0.08,
}
PROVIDER = {"duckduckgo": "bing", "yahoo": "bing", "startpage": "google"}
STALLS = ["mojeek", "brave", "startpage", "duckduckgo"]


class Panic(BaseException):
    """What a Rust panic inside primp looks like from Python."""


@pytest.fixture
def web(monkeypatch, tmp_path):
    """Run one search over stub ddgs engines, asked in the order of ``LATENCY``."""
    if tuple(map(int, version("ddgs").split(".")[:2])) < (9, 4):
        pytest.skip("ddgs before 9.4 does not ask every engine in turn")
    from ddgs import engines
    from ddgs.exceptions import TimeoutException
    from ddgs.results import TextResult

    monkeypatch.setenv("SUPERSEARCH_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(search_module, "MIN_TURN", 0.1, raising=False)
    test_over = threading.Event()

    def run(hits, seconds=(), errors=(), source="ddg", socket_timeout=1.0, deadline=1.2):
        # Lexology has its own copy of the timeout. The stubs check the one they were given.
        monkeypatch.setattr(search_module, "ENGINE_TIMEOUT", socket_timeout)
        monkeypatch.setattr(ssrn_lexology_source, "DEFAULT_ENGINE_TIMEOUT", socket_timeout)
        latency = {**LATENCY, **dict(seconds)}
        errors = dict.fromkeys(errors, RuntimeError("blocked")) | (
            errors if isinstance(errors, dict) else {}
        )
        asked = []

        def stub(engine_name, rank):
            class Engine:
                name = engine_name
                provider = PROVIDER.get(engine_name, engine_name)
                priority = -rank

                def __init__(self, proxy=None, timeout=None, verify=True):
                    assert timeout == socket_timeout
                    self.timeout = timeout

                def search(self, query, **options):
                    asked.append(self.name)
                    needed = latency[self.name]
                    test_over.wait(None if needed is HANG else min(needed, self.timeout))
                    if needed is HANG or needed > self.timeout:
                        raise TimeoutException("operation timed out")
                    if self.name in errors:
                        raise errors[self.name]
                    return [
                        TextResult(title=query, href=url, body=query)
                        for url in hits.get(self.name, [])
                    ]

            return Engine

        monkeypatch.setitem(
            engines.ENGINES, "text", {name: stub(name, i) for i, name in enumerate(LATENCY)}
        )
        receipt = fanout_search("topic", sources=[source], deadline_seconds=deadline)
        assert len(asked) == len(set(asked)), "an engine was asked twice"
        return receipt, receipt["sources"][0], asked

    yield run
    test_over.set()


def _posts(name, count):
    return [f"https://x.com/{name}/status/{index}" for index in range(count)]


def _each_engine(said):
    return "; ".join(f"{name} {said}" for name in sorted(LATENCY))


UNCLEAR = "HTTP status not seen, no results parsed"  # The stubs send no HTTP request.


def _no_answer(engines):
    return f"DDGS got no answer from: {', '.join(sorted(engines))}"


def _unread(*hits_or_named):
    """What is said about the engines that answered without a result. The others are given."""
    names = sorted(set(LATENCY) - set(hits_or_named))
    return ("Some DDGS engines answered, but no results were read. Blocked or empty, cannot tell: "
            + "; ".join(f"{name} {UNCLEAR}" for name in names))


def _source_threads_end():
    """Whether every source thread stops, rather than waiting for an engine for good."""
    threads = [t for t in threading.enumerate() if t.name == "supersearch-ddg"]
    for thread in threads:
        thread.join(timeout=2)
    return not any(thread.is_alive() for thread in threads)


@pytest.mark.parametrize(
    ("source", "stalls"),
    [("ddg", 1), ("ddg", 2), ("ddg", 4), ("twitter", 2), ("lexology", 2)],
)
def test_hits_survive_engine_stalls_and_the_receipt_names_the_engines(web, source, stalls):
    stalled = STALLS[:stalls]
    hits = {"wikipedia": _posts("wikipedia", 1), "grokipedia": _posts("grokipedia", 1)}
    receipt, leg, asked = web(hits, dict.fromkeys(stalled, STALL), source=source)

    assert {row["url"] for row in receipt["results"]} == {*hits["wikipedia"], *hits["grokipedia"]}
    assert receipt["status"] == "partial"
    assert (leg["status"], leg["result_count"]) == ("degraded", 2)
    assert leg["diagnostics"] == [_no_answer(stalled), _unread(*hits, *stalled)]
    assert set(asked) == set(LATENCY)


@pytest.mark.parametrize("stalls", [0, 1, 2, 4])
def test_engine_stalls_do_not_use_up_the_turn_of_a_later_engine(web, stalls):
    receipt, leg, asked = web({"yahoo": _posts("yahoo", 3)}, dict.fromkeys(STALLS[:stalls], STALL))

    assert "yahoo" in asked
    assert receipt["status"] == "ok"
    assert (leg["status"], leg["result_count"], leg["diagnostics"]) == ("completed", 3, [])


def test_receipt_separates_engines_never_asked_from_engines_that_never_answered(web, monkeypatch):
    # With the real 1 s minimum turn, mojeek may use all the time this deadline has left.
    monkeypatch.setattr(search_module, "MIN_TURN", 1.0, raising=False)
    hits = {"wikipedia": _posts("wikipedia", 1)}
    receipt, leg, asked = web(hits, {"mojeek": STALL}, deadline=0.8)

    assert set(asked) == {"wikipedia", "grokipedia", "mojeek"}
    assert (receipt["status"], leg["status"], leg["result_count"]) == ("partial", "degraded", 1)
    assert leg["diagnostics"] == [
        _no_answer(["mojeek"]),
        "DDGS ran out of time before asking: brave, duckduckgo, startpage, yahoo",
        _unread(*set(LATENCY) - {"grokipedia"}),
    ]


def test_stalls_without_hits_still_time_out_at_the_deadline(web):
    receipt, leg, _ = web({}, dict.fromkeys(STALLS, STALL))

    assert receipt["status"] == "unavailable"
    assert (leg["status"], leg["result_count"]) == ("timed_out", 0)
    assert leg["diagnostics"] == ["missed the 1.2s overall search deadline"]


@pytest.mark.parametrize("source", ["ddg", "twitter", "lexology"])
def test_stall_without_hits_that_ends_before_the_deadline_names_the_engine(web, source):
    receipt, leg, _ = web({}, {"mojeek": STALL}, source=source, socket_timeout=0.4)

    assert receipt["status"] == "unavailable"
    assert (leg["status"], leg["result_count"]) == ("failed", 0)
    assert leg["diagnostics"] == [
        _no_answer(["mojeek"]),
        "No web results: some engines refused or failed. The rest: blocked or empty, cannot "
        f"tell ({_each_engine(UNCLEAR).replace(f'mojeek {UNCLEAR}', 'mojeek no answer')})",
    ]


@pytest.mark.parametrize(
    ("hits", "errors", "status", "count", "diagnostics"),
    [
        ({name: _posts(name, 1) for name in LATENCY}, (), "completed", 3, []),
        ({"wikipedia": _posts("wikipedia", 1)}, (), "degraded", 1, [_unread("wikipedia")]),
        ({"wikipedia": _posts("wikipedia", 1)}, STALLS, "degraded", 1,
         ["Some DDGS engines refused or failed: "
          + "; ".join(f"{name} failed" for name in sorted(STALLS)), _unread("wikipedia", *STALLS)]),
        ({}, (), "failed", 0, ["Error searching: No web results: blocked or empty, cannot tell "
                             f"({_each_engine(UNCLEAR)})"]),
        ({}, LATENCY, "failed", 0, ["Error searching: blocked. No web results: every engine refused "
                                  f"or failed ({_each_engine('failed')})"]),
    ],
)
def test_searches_without_a_stall_report_what_happened(web, hits, errors, status, count, diagnostics):
    _, leg, asked = web(hits, errors=errors if errors is not LATENCY else list(LATENCY))

    assert (leg["status"], leg["result_count"], leg["diagnostics"]) == (status, count, diagnostics)
    assert set(asked) == set(LATENCY) or count == 3  # ddgs stops when it has enough.


def test_slow_engine_keeps_its_hits_when_it_answers_after_its_turn(web):
    _, leg, _ = web({"mojeek": _posts("mojeek", 3)}, {"mojeek": 0.7})

    assert (leg["status"], leg["result_count"], leg["diagnostics"]) == ("completed", 3, [])


def test_late_answer_does_not_count_for_the_engine_whose_turn_it_is(web):
    # duckduckgo and yahoo share a provider. ddgs skips yahoo if duckduckgo had hits.
    hits = {"wikipedia": _posts("wikipedia", 1), "yahoo": _posts("yahoo", 3)}
    seconds = {"wikipedia": 0.3, "duckduckgo": 0.2}
    seconds.update(dict.fromkeys(["mojeek", "brave", "startpage"], 0.01))
    _, leg, asked = web(hits, seconds)

    assert "yahoo" in asked
    assert (leg["status"], leg["result_count"]) == ("completed", 3)


def test_only_a_complete_web_answer_is_written_to_the_cache(web, tmp_path):
    hits = {"wikipedia": _posts("wikipedia", 1)}
    for _ in range(2):
        _, leg, asked = web(hits, {"mojeek": STALL})
        assert asked and leg["status"] == "degraded"
        assert list(tmp_path.iterdir()) == []

    _, leg, _ = web(hits)  # Short of results, next to answers that could not be read.
    assert leg["status"] == "degraded" and list(tmp_path.iterdir()) == []

    hits = {"wikipedia": _posts("wikipedia", 3)}
    web(hits)
    (entry,) = tmp_path.iterdir()
    assert [row["url"] for row in json.loads(entry.read_text())["payload"]] == hits["wikipedia"]
    _, leg, asked = web(hits)
    assert (asked, leg["status"], leg["result_count"]) == ([], "completed", 3)


def test_engines_are_still_asked_when_no_thread_can_start_for_them(web, monkeypatch):
    start = threading.Thread.start

    def refuse_engines(thread):
        if thread.name.startswith("supersearch-ddgs-"):
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", refuse_engines)
    _, leg, asked = web({"wikipedia": _posts("wikipedia", 1)})

    assert (leg["status"], leg["result_count"]) == ("degraded", 1)
    assert leg["diagnostics"] == [_unread("wikipedia")]
    assert set(asked) == set(LATENCY)
    assert _source_threads_end()


@pytest.mark.parametrize(
    ("hits", "panics", "status", "count", "diagnostics"),
    [
        ({"wikipedia": _posts("wikipedia", 1)}, ["mojeek"], "degraded", 1,
         ["Some DDGS engines refused or failed: mojeek failed", _unread("wikipedia", "mojeek")]),
        ({}, list(LATENCY), "failed", 0, ["Error searching: Panic: index out of range. No web results: "
                                        f"every engine refused or failed ({_each_engine('failed')})"]),
    ],
)
def test_a_panic_in_an_engine_counts_as_an_engine_error(
    web, hits, panics, status, count, diagnostics
):
    _, leg, _ = web(hits, errors=dict.fromkeys(panics, Panic("index out of range")))

    assert (leg["status"], leg["result_count"], leg["diagnostics"]) == (status, count, diagnostics)
    assert _source_threads_end()


def test_source_thread_ends_at_the_deadline_when_engines_hang(web):
    _, leg, _ = web({}, dict.fromkeys(LATENCY, HANG), deadline=0.5)

    assert (leg["status"], leg["result_count"]) == ("timed_out", 0)
    assert _source_threads_end()


# These run on every ddgs release, including those the ``web`` fixture skips.


class OldDdgs:
    """How ddgs 9.1.0 to 9.2.3 works: engines have no name and are asked all at once."""

    def __init__(self, *searches):
        self.engines = [type(name, (), {"search": staticmethod(f)})() for name, f in searches]

    def _get_engines(self, category, backend):
        return self.engines

    def text(self, query, *, max_results, backend):
        rows = []
        with ThreadPoolExecutor() as pool:
            for future in [pool.submit(e.search, query) for e in self._get_engines("text", backend)]:
                try:
                    rows += future.result() or []
                except Exception:
                    pass
        return rows[:max_results]


def _search(ddgs, seconds):
    """Search with a deadline. Fails if the search outlives it by more than 2 s."""
    searcher = DuckDuckGoSearch(use_cache=False)
    searcher.ddgs = ddgs
    outcome = []

    def run():
        with capture_diagnostics() as notes:
            hits = searcher.search("topic", deadline=time.monotonic() + seconds)
        outcome.append(([hit.url for hit in hits], notes))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout=max(0, seconds) + 2)
    assert outcome, "the search did not end near its deadline"
    return outcome[0]


def _hit(query, **options):
    return [_mk_ddg_result(query, "https://example.org/", "")]


def test_engines_without_a_name_keep_their_hits():
    assert _search(OldDdgs(("Wikipedia", _hit)), 1) == (["https://example.org/"], [])


@pytest.mark.parametrize("found", [[_hit], []])
def test_a_direct_search_ends_at_its_deadline_and_names_the_silent_engine(found):
    test_over = threading.Event()
    engines = [("Wikipedia", search) for search in found]
    ddgs = OldDdgs(*engines, ("Mojeek", lambda query: test_over.wait(30) and None))
    try:
        urls, notes = _search(ddgs, 0.5)
    finally:
        test_over.set()

    assert urls == ["https://example.org/" for _ in found]
    assert notes == [_no_answer(["mojeek"])]


def _engine_using(client):
    """An engine that reaches its HTTP client the way every engine in ddgs 9.1 and later does."""

    class Wikipedia:
        http_client = SimpleNamespace(client=client)

        def search(self, query, **options):
            self.http_client.client.set_cookies("https://example.org", {})
            self.http_client.client.request("GET", "https://example.org")
            time.sleep(0.6)
            self.http_client.client.request("GET", "https://example.org")
            return _hit(query)

    return Wikipedia()


@pytest.mark.parametrize(
    ("seconds", "own_timeout", "sent"),
    [
        (60, 10, [None, None]),  # Plenty of time, so ddgs's own timeout stays in charge.
        (4, 10, [4.1, 3.5]),
        (4, 1, [None, None]),
        (4, None, [4.1, 3.5]),
    ],
)
def test_requests_end_just_after_the_deadline(seconds, own_timeout, sent):
    timeouts = []
    client = SimpleNamespace(
        set_cookies=lambda url, cookies: None,
        request=lambda method, url, **options: timeouts.append(options.get("timeout")),
    )
    ddgs = OldDdgs()
    ddgs.engines, ddgs._timeout = [_engine_using(client)], own_timeout

    assert _search(ddgs, seconds) == (["https://example.org/"], [])
    assert timeouts == [value and pytest.approx(value, abs=0.3) for value in sent]
    assert ddgs.engines[0].http_client.client is client, "an engine ddgs may reuse was changed"


def test_an_engine_sends_no_second_request_after_the_deadline():
    sent = []
    client = SimpleNamespace(
        set_cookies=lambda url, cookies: None, request=lambda *args, **options: sent.append(args)
    )
    ddgs = OldDdgs()
    ddgs.engines = [_engine_using(client)]

    assert _search(ddgs, 0.3) == ([], [_no_answer(["wikipedia"])])
    for thread in [t for t in threading.enumerate() if t.name == "supersearch-ddgs-wikipedia"]:
        thread.join(timeout=2)
    assert len(sent) == 1


def test_no_engine_is_asked_once_the_deadline_has_passed():
    asked = []
    ddgs = OldDdgs(("Late", lambda query: asked.append(query)))

    assert _search(ddgs, -1) == ([], ["DDGS ran out of time before asking: late"])
    assert asked == []


@pytest.mark.parametrize("stalled", [False, True])
def test_engines_of_the_installed_ddgs_keep_their_hits(stalled, monkeypatch):
    """Only HTTP is replaced, so every engine field and the scheduler are the real ones."""
    http_client = pytest.importorskip("ddgs.http_client")
    from ddgs.engines import ENGINES

    if "wikipedia" not in ENGINES["text"]:
        pytest.skip("ddgs before 9.1.1 has no Wikipedia engine")
    # DDGS 9.16.2 disabled Mojeek. Older releases also have different engine sets.
    engines = ENGINES["text"]
    second = next((name for name in ("mojeek", "startpage", "duckduckgo") if name in engines), None)
    assert second is not None, "need a second enabled text engine"
    second_host = urlsplit(engines[second].search_url).hostname
    requested = threading.Event()
    test_over = threading.Event()
    page = "https://en.wikipedia.org/wiki/Topic"
    article = {
        "title": "Topic", "extract": "topic", "content_urls": {"desktop": {"page": page}},
        "query": {"pages": {"1": {"extract": "topic"}}},
    }

    def request(self, method, url, **options):
        if urlsplit(url).hostname == second_host:
            requested.set()
        if "wikipedia.org" not in url:
            if stalled:
                test_over.wait(30)
            return SimpleNamespace(status_code=503, text="")
        opensearch = ["topic", ["Topic"], [""], [page]]
        body = opensearch if "opensearch" in url else article
        return SimpleNamespace(status_code=200, text=json.dumps(body))

    monkeypatch.setattr(http_client.HttpClient, "request", request)
    searcher = DuckDuckGoSearch(backend=["wikipedia", second], use_cache=False)
    try:
        with capture_diagnostics() as notes:
            hits = searcher.search("topic", deadline=time.monotonic() + 1)
    finally:
        test_over.set()

    assert requested.is_set(), f"{second} was never asked"
    assert [hit.url for hit in hits] == [page]
    refused = f"Some DDGS engines refused or failed: {second} HTTP 503"
    assert notes == [_no_answer([second]) if stalled else refused]


def test_a_result_limit_of_zero_still_means_no_limit():
    searcher = DuckDuckGoSearch(use_cache=False)
    searcher.ddgs = MagicMock()
    searcher.ddgs.text.return_value = _hit("topic")

    assert len(searcher.search("topic", max_results=0, deadline=time.monotonic() + 1)) == 1


def test_lexology_file_still_works_without_the_package(monkeypatch):
    for name in ("supersearch", "supersearch.search", "supersearch.diagnostics"):
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.setattr("ddgs.DDGS.text", lambda self, query, **options: _hit(query))
    source = runpy.run_path(ssrn_lexology_source.__file__)["LexologySource"]()

    assert [hit.url for hit in source.search("topic")] == ["https://example.org/"]
