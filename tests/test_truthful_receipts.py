"""A receipt says what each source did. All HTTP is replaced."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from ddgs.exceptions import DDGSException, TimeoutException

from supersearch import cache, fanout_search, sources
from supersearch.product import unavailable_sources
from supersearch.receipt_coverage import project_coverage
from supersearch.search import DuckDuckGoSearch, web_search
from supersearch.trace import EngineLog, capture_trace

ROOT = Path(__file__).resolve().parents[1]
ATOM = b'<feed xmlns="http://www.w3.org/2005/Atom">%s</feed>'
ARXIV_ERROR = ATOM % (
    b"<entry><id>http://arxiv.org/api/errors#x</id><title>Error</title>"
    b"<summary>bad id</summary></entry>"
)
ARXIV_LOST_PAGE = ATOM % (
    b'<x:totalResults xmlns:x="http://a9.com/-/spec/opensearch/1.1/">12</x:totalResults>'
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERSEARCH_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(sources, "_ARXIV_LAST_REQUEST", None)


def _http(monkeypatch, status=200, **fields):
    """Answer every request with one response. Returns the list of requests."""
    asked = []

    def get(url, **options):
        asked.append((url, options))
        response = Mock(status_code=status, headers={}, **fields)
        if status >= 400:
            response.raise_for_status.side_effect = RuntimeError(f"HTTP {status}")
        return response

    monkeypatch.setattr("requests.get", get)
    monkeypatch.setattr("requests.request", lambda method, url, **options: get(url, **options))
    return asked


def _one(source, query="q", **options):
    receipt = fanout_search(query, sources=[source], deadline_seconds=5, **options)
    project_coverage(receipt)  # Status and counts agree with each other.
    _validate(receipt)
    return receipt, receipt["sources"][0]


def _validate(receipt):
    jsonschema = pytest.importorskip("jsonschema")
    path = ROOT / "docs" / "search-receipt-v1.schema.json"
    jsonschema.Draft202012Validator(
        json.loads(path.read_text()), format_checker=jsonschema.FormatChecker()
    ).validate(receipt)


# --- Web source ----------------------------------------------------------------


def _ddgs_http(monkeypatch, status):
    http_client = pytest.importorskip("ddgs.http_client")

    def request(self, method, url, **options):
        if "wikipedia" in url:
            return SimpleNamespace(status_code=200, text='["q",[],[],[]]')
        if "grokipedia" in url:
            return SimpleNamespace(status_code=200, text='{"results":[]}')
        return SimpleNamespace(status_code=status, text="<html><body>x</body></html>")

    monkeypatch.setattr(http_client.HttpClient, "request", request)


@pytest.mark.parametrize("parallel", [True, False])
def test_a_blocked_web_search_does_not_look_like_an_unclear_one(monkeypatch, parallel):
    _ddgs_http(monkeypatch, 403)
    _, blocked = _one("ddg", parallel=parallel)
    _ddgs_http(monkeypatch, 200)
    _, unclear = _one("ddg", parallel=parallel)

    assert blocked["status"] == unclear["status"] == "failed"
    assert blocked["diagnostics"] != unclear["diagnostics"]
    assert "refused or failed" in blocked["diagnostics"][-1]
    assert "HTTP 403" in blocked["diagnostics"][-1]
    assert "blocked or empty, cannot tell" in unclear["diagnostics"][-1]
    assert "HTTP 403" not in unclear["diagnostics"][-1]
    assert ("http_error", 403) in {(r["outcome"], r["http_status"]) for r in blocked["engines"]}
    assert ("nothing_parsed", 200) in {(r["outcome"], r["http_status"]) for r in unclear["engines"]}
    assert {row["http_status"] for row in unclear["engines"]} == {200}


@pytest.mark.parametrize(
    ("statuses", "said"),
    [
        ([403, 202], "every engine refused or failed (a HTTP 403; b HTTP 202)"),
        ([200, 200], "blocked or empty, cannot tell "
                     "(a HTTP 200, no results parsed; b HTTP 200, no results parsed)"),
        ([429, 200], "some engines refused or failed. The rest: blocked or empty, cannot tell "
                     "(a HTTP 429; b HTTP 200, no results parsed)"),
    ],
)
def test_the_reason_never_claims_more_than_the_statuses_show(statuses, said):
    log = EngineLog()
    for name, status in zip("ab", statuses):
        log.responded(name, status)
        log.answered(name, 0)

    assert log.explain_no_results() == f"No web results: {said}"


class _Client:
    """What ddgs calls ``HttpClient``: a wrapper around the client that sends the request."""

    def __init__(self, answer):
        self.client = SimpleNamespace(request=answer)

    def request(self, *args):
        try:
            return self.client.request(*args)
        except OSError:
            return SimpleNamespace(status_code=500)  # As ddgs 9.1 and 9.2 do.


class _Engine:
    name = "brave"

    def search(self, query):
        self.http_client.request("GET", query)
        return []


class _Ddgs:
    """Engines shared by every search, as ddgs shares them."""

    def __init__(self, answer):
        self.engine = _Engine()
        self.engine.http_client = _Client(answer)

    def _get_engines(self, category, backend):
        return [self.engine]

    def text(self, query, *, max_results):
        for engine in self._get_engines("text", "auto"):
            engine.search(query)
        raise DDGSException("No results found.")


def test_concurrent_searches_keep_their_engine_statuses_apart():
    both_asked = threading.Barrier(2)

    def answer(method, query, **options):
        both_asked.wait(5)
        return SimpleNamespace(status_code=int(query))

    ddgs = _Ddgs(answer)
    original = ddgs.engine.http_client.client

    def search(status):
        with capture_trace() as traced:
            with pytest.raises(DDGSException):
                web_search(ddgs, status, max_results=3, deadline=None)
        return traced.fields()["engines"][0]["http_status"]

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(search, ["429", "202"])) == [429, 202]
    assert ddgs.engine.http_client.client is original


def test_a_made_up_status_is_not_reported():
    def refuse(method, query, **options):
        raise ConnectionError("no route")

    with capture_trace() as traced, pytest.raises(DDGSException, match="brave failed"):
        web_search(_Ddgs(refuse), "q", max_results=3, deadline=None)
    (row,) = traced.fields()["engines"]
    assert (row["outcome"], row["http_status"]) == ("error", None)


class _HitEngine(_Engine):
    def search(self, query):
        super().search(query)
        host = "x.com/a/status" if "x.com" in query else f"{self.name}.example"
        return [{"title": "t", "href": f"https://{host}/{i}"} for i in range(self.count)]


class _Mixed:
    """A ddgs whose engines each answer with their own status and number of hits."""

    def __init__(self, **engines):
        self.all = []
        for name, (status, count) in engines.items():
            engine = _HitEngine()
            engine.name, engine.count = name, count
            engine.http_client = _Client(lambda *a, s=status, **k: SimpleNamespace(status_code=s))
            self.all.append(engine)

    def _get_engines(self, category, backend):
        return self.all

    def text(self, query, *, max_results, **options):
        hits = []
        for engine in self._get_engines("text", "auto"):
            hits += engine.search(query)
        return hits[:max_results]


def _use_ddgs(monkeypatch, ddgs):
    for module in ("ddgs", "supersearch.search", "supersearch.sources_ext.ssrn_lexology_source"):
        monkeypatch.setattr(f"{module}.DDGS", lambda **options: ddgs)


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("source", ["ddg", "twitter", "x", "lexology"])
def test_short_results_with_refused_engines_are_degraded_and_not_cached(
    monkeypatch, tmp_path, source, parallel
):
    _use_ddgs(monkeypatch, _Mixed(yahoo=(200, 1), brave=(403, 0), mojeek=(429, 0)))
    receipt, leg = _one(source, max_per_source=3, parallel=parallel)

    assert (receipt["status"], leg["status"], leg["result_count"]) == ("partial", "degraded", 1)
    assert "brave HTTP 403; mojeek HTTP 429" in leg["diagnostics"][0]
    assert "yahoo" not in leg["diagnostics"][0]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("source", ["ddg", "twitter", "x", "lexology"])
def test_short_results_next_to_an_unreadable_page_are_degraded_and_not_cached(
    monkeypatch, tmp_path, source, parallel
):
    # The page may have been a block that looks normal.
    _use_ddgs(monkeypatch, _Mixed(yahoo=(200, 1), brave=(200, 0)))
    receipt, leg = _one(source, max_per_source=3, parallel=parallel)

    assert (receipt["status"], leg["status"], leg["result_count"]) == ("partial", "degraded", 1)
    (said,) = leg["diagnostics"]
    assert "cannot tell: brave HTTP 200" in said and "yahoo" not in said
    assert list(tmp_path.iterdir()) == []


def test_short_results_next_to_a_silent_engine_are_degraded_without_a_deadline(monkeypatch, tmp_path):
    ddgs = _Mixed(yahoo=(200, 1), brave=(200, 0))

    def silent(*args, **options):
        raise TimeoutException("timed out")

    ddgs.all[1].http_client = SimpleNamespace(client=SimpleNamespace(request=silent), request=silent)
    class Patient(type(ddgs)):
        def text(self, query, *, max_results, **options):  # ddgs skips an engine that fails.
            hits = []
            for engine in self._get_engines("text", "auto"):
                try:
                    hits += engine.search(query)
                except TimeoutException:
                    pass
            return hits

    ddgs.__class__ = Patient
    _use_ddgs(monkeypatch, ddgs)
    _, leg = _one("ddg", max_per_source=3, parallel=False)
    assert (leg["status"], leg["diagnostics"]) == ("degraded", ["DDGS got no answer from: brave"])
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "engines",
    [
        {"yahoo": (200, 3), "brave": (403, 0)},  # Enough results. The refusal cost nothing.
        {"yahoo": (200, 3), "brave": (200, 0)},
        {"yahoo": (200, 1), "brave": (200, 1)},  # Few results, and every engine had some.
    ],
)
def test_other_web_results_are_completed_and_cached(monkeypatch, tmp_path, engines):
    _use_ddgs(monkeypatch, _Mixed(**engines))
    _, leg = _one("ddg", max_per_source=3)
    assert (leg["status"], leg["diagnostics"]) == ("completed", [])
    assert len(list(tmp_path.iterdir())) == 1


class _Ddgs90:
    """ddgs 9.0: one client and no engine objects. ``text`` returns [] for an empty page."""

    def __init__(self, status, count):
        self.client = SimpleNamespace(request=lambda *a, **k: SimpleNamespace(status_code=status))
        self.count = count

    def text(self, query, *, max_results, **options):
        if self.client.request("GET", query).status_code != 200:
            raise DDGSException("https://www.bing.com/search 403 Ratelimit")
        return [{"title": "t", "href": f"https://e.example/{i}"} for i in range(self.count)]


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize(
    ("status", "count", "state", "outcome", "said"),
    [
        (200, 1, "completed", "results", ""),
        (200, 0, "failed", "nothing_parsed", "blocked or empty, cannot tell"),
        (403, 0, "failed", "http_error", "refused or failed"),
    ],
)
def test_ddgs_90_receipts_agree_with_themselves(
    monkeypatch, parallel, status, count, state, outcome, said
):
    _use_ddgs(monkeypatch, _Ddgs90(status, count))
    _, leg = _one("ddg", parallel=parallel)
    (row,) = leg["engines"]
    assert (leg["status"], leg["result_count"]) == (state, count)
    assert (row["outcome"], row["http_status"], row["result_count"]) == (outcome, status, count)
    assert said in " ".join(leg["diagnostics"])


@pytest.mark.skipif(find_spec("ddgs.http_client") is not None, reason="only ddgs 9.0 has no http_client")
@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("found", [2, 0])
def test_the_installed_ddgs_90_is_counted_correctly(monkeypatch, found, parallel):
    page = "".join(
        f'<li class="b_algo"><h2><a href="https://e.example/{i}">t</a></h2><p>b</p></li>'
        for i in range(found)
    )
    html = f"<html><body><ol>{page or 'nothing'}</ol></body></html>"
    client = Mock(request=Mock(return_value=Mock(status_code=200, text=html)))
    monkeypatch.setattr("primp.Client", lambda **options: client)
    monkeypatch.setattr("ddgs.DDGS._sleep", lambda self, sleeptime=0: None)
    _, leg = _one("ddg", max_per_source=2, parallel=parallel)
    (row,) = leg["engines"]
    assert (leg["status"], leg["result_count"], row["result_count"], row["http_status"]) == (
        "completed" if found else "failed", found, found, 200
    )
    assert row["outcome"] == ("results" if found else "nothing_parsed")


class _SealedEngine:
    """A future engine whose ``search`` cannot be replaced."""

    name = "brave"
    hits = [{"title": "t", "href": "https://e.example/", "body": ""}]

    @property
    def search(self):
        return lambda query: self.hits


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("found", [True, False])
def test_an_engine_that_cannot_be_watched_still_searches(monkeypatch, tmp_path, parallel, found):
    if not found:
        monkeypatch.setattr(_SealedEngine, "hits", [])
    ddgs = _Mixed()
    ddgs.all = [_SealedEngine()]
    _use_ddgs(monkeypatch, ddgs)
    receipt, leg = _one("ddg", parallel=parallel, max_per_source=3)

    assert len(receipt["results"]) == found
    assert leg["engines"] == [
        {"name": "brave", "outcome": "not_seen", "http_status": None, "result_count": 0}
    ]
    assert leg["status"] == ("degraded" if found else "failed")
    said = " ".join(leg["diagnostics"])
    assert "cannot see" in said and "every engine" not in said
    assert list(tmp_path.iterdir()) == []


def test_no_query_is_recorded_when_ddgs_stops_before_asking(monkeypatch):
    class Broken(_Mixed):
        def text(self, query, **options):
            raise DDGSException("Invalid backend")

    _use_ddgs(monkeypatch, Broken())
    _, leg = _one("ddg")
    assert (leg["status"], leg["query_sent"]) == ("failed", None)
    assert "Invalid backend" in leg["diagnostics"][0]


# --- Query sent ----------------------------------------------------------------

LONG = "open source Python library for structured LLM output with Pydantic"


@pytest.mark.parametrize(
    ("source", "field", "sent"),
    [
        ("github", "q", "open source Python library"),
        ("hn", "query", "open source Python library structured"),
        ("arxiv", "search_query", "all:open AND all:source AND all:Python AND all:library AND "
                                  "all:structured AND all:LLM AND all:output AND all:Pydantic"),
        ("semantic_scholar", "query", LONG),
    ],
)
def test_receipt_holds_the_query_that_was_sent(monkeypatch, source, field, sent):
    asked = _http(monkeypatch, json=lambda: {"items": [], "hits": [], "data": []}, content=ATOM % b"")
    receipt, leg = _one(source, LONG)

    assert asked[0][1]["params"][field] == sent
    assert (receipt["query"], leg["query_sent"]) == (LONG, sent)


def test_no_query_is_recorded_when_none_was_sent(monkeypatch):
    asked = _http(monkeypatch)
    _, leg = _one("arxiv", "cats OR dogs")

    assert (asked, leg["status"], leg["query_sent"]) == ([], "failed", None)


def test_a_source_that_misses_the_deadline_still_shows_its_query(monkeypatch):
    test_over = threading.Event()
    monkeypatch.setattr("requests.get", lambda *args, **options: test_over.wait(5))
    try:
        receipt = fanout_search(LONG, sources=["github"], deadline_seconds=0.2)
    finally:
        test_over.set()

    leg = receipt["sources"][0]
    assert (leg["status"], leg["query_sent"]) == ("timed_out", "open source Python library")


@pytest.mark.parametrize("source", sorted(sources._source_map()))
def test_every_source_records_its_query(monkeypatch, source):
    refuse = Mock(side_effect=OSError("offline"))
    for name in ("requests.get", "requests.sessions.Session.request"):
        monkeypatch.setattr(name, refuse)
    monkeypatch.setattr("primp.Client", lambda **options: Mock(request=refuse))
    _, leg = _one(source, "sqlite")

    if source in unavailable_sources():
        assert leg["query_sent"] is None
    else:
        assert "sqlite" in leg["query_sent"]


# --- "completed" ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "fields", "reason"),
    [
        ("hn", {"json": lambda: {"message": "index unavailable"}}, "index unavailable"),
        ("hn", {"json": lambda: {"hits": None}}, "list of hits"),
        ("github", {"json": lambda: {"message": "Validation Failed"}}, "Validation Failed"),
        ("github", {"json": lambda: ["items"]}, "list of items"),
        ("github", {"json": lambda: {"incomplete_results": True, "items": []}}, "incomplete"),
        ("arxiv", {"content": b"<html><body>maintenance</body></html>"}, "Atom feed"),
        ("arxiv", {"content": ARXIV_ERROR}, "bad id"),
        ("arxiv", {"content": ARXIV_LOST_PAGE}, "reports 12 matches"),
    ],
)
def test_an_answer_that_is_not_a_result_list_is_failed(monkeypatch, source, fields, reason):
    _http(monkeypatch, **fields)
    receipt, leg = _one(source)

    assert (receipt["status"], receipt["results"]) == ("unavailable", [])
    assert (leg["status"], leg["result_count"]) == ("failed", 0)
    assert reason in leg["diagnostics"][0]


EXPECTED_LISTS = {
    # source: (key named in the diagnostic, a true empty answer, matches reported but not sent)
    "hn": ("hits", {"nbHits": 0, "hits": []}, {"nbHits": 7, "hits": []}),
    "github": ("items", {"total_count": 0, "items": []}, {"total_count": 7, "items": []}),
    "github_deep": ("items", {"total_count": 0, "items": []}, {"total_count": 7, "items": []}),
    "semantic_scholar": ("data", {"total": 0, "offset": 0}, {"total": 7, "data": []}),
    "searxng": ("results", {"results": []}, None),
    "marginalia": ("results", {"results": []}, None),
    "wiby": ("results", [], None),
    "qwant": ("mainline", {"data": {"result": {"items": {"mainline": []}}}}, None),
}


def _json(monkeypatch, body):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    return _http(monkeypatch, json=lambda: body, text=json.dumps(body))


@pytest.mark.parametrize("body", [{"message": "index unavailable"}, {"error": "over quota"}, None, 7])
@pytest.mark.parametrize("source", sorted(EXPECTED_LISTS))
def test_an_answer_without_the_expected_list_is_failed(monkeypatch, source, body):
    _json(monkeypatch, body)
    receipt, leg = _one(source)
    assert (receipt["status"], leg["status"], leg["result_count"]) == ("unavailable", "failed", 0)
    assert f"list of {EXPECTED_LISTS[source][0]}" in leg["diagnostics"][0]
    if isinstance(body, dict):
        assert next(iter(body.values())) in leg["diagnostics"][0]


@pytest.mark.parametrize("source", sorted(EXPECTED_LISTS))
def test_an_empty_list_is_completed_unless_matches_were_reported(monkeypatch, source):
    _, empty, lost = EXPECTED_LISTS[source]
    _json(monkeypatch, empty)
    receipt, leg = _one(source)
    assert (receipt["status"], leg["status"], leg["diagnostics"]) == ("no_results", "completed", [])
    if lost:
        _json(monkeypatch, lost)
        _, leg = _one(source)
        assert leg["status"] == "failed" and "reports 7 matches" in leg["diagnostics"][0]


@pytest.mark.parametrize(
    ("source", "body"),
    [
        ("hn", {"hits": [{}, {"objectID": " "}, None, {"objectID": "1", "title": "Kept"}]}),
        ("semantic_scholar", {"data": [{"title": "x"}, {"paperId": ""}, None,
                                       {"paperId": "ab12", "title": "Kept"}]}),
    ],
)
def test_no_link_is_made_up_for_a_record_without_an_id(monkeypatch, source, body):
    _json(monkeypatch, body)
    receipt, leg = _one(source, max_per_source=5)
    assert (leg["status"], leg["result_count"]) == ("degraded", 1)
    assert "3 result(s) that could not be read" in leg["diagnostics"][0]


@pytest.mark.parametrize("count", [1, 3])
def test_searxng_names_its_unresponsive_engines(monkeypatch, count):
    rows = [{"title": "t", "url": f"https://e.example/{i}", "engine": "bing"} for i in range(count)]
    _json(monkeypatch, {
        "results": rows, "unresponsive_engines": [["google", "CAPTCHA"], ["qwant", "timeout"]],
    })
    _, leg = _one("searxng", max_per_source=3)
    assert [(e["name"], e["outcome"], e["result_count"]) for e in leg["engines"]] == [
        ("bing", "results", count), ("google", "error", 0), ("qwant", "no_answer", 0)]
    if count == 3:  # As with DDGS, a refusal that cost nothing does not degrade the source.
        assert (leg["status"], leg["diagnostics"]) == ("completed", [])
    else:
        assert leg["status"] == "degraded"
        assert "google (CAPTCHA), qwant (timeout)" in leg["diagnostics"][0]


SPARQL = '<sparql xmlns="http://www.w3.org/2005/sparql-results#"><results>%s</results></sparql>'
EU_ROW = (
    '<result><binding name="celex"><literal>32024R1689</literal></binding>'
    '<binding name="title"><literal>AI Act</literal></binding></result>'
)


@pytest.mark.parametrize(
    ("query", "status", "page", "state", "count", "said"),
    [
        ("q", 503, "", "failed", 0, "503"),
        ("q", 200, "<html><body>maintenance</body></html>", "failed", 0, "SPARQL"),
        ("q", 200, "not xml", "failed", 0, "EUR-Lex search failed"),
        ("GDPR", 503, "", "degraded", 1, "built-in"),
        ("GDPR", 200, SPARQL % "", "degraded", 1, "built-in"),
        ("q", 200, SPARQL % "", "failed", 0, "does not show that no document exists"),
        ("q", 200, SPARQL % EU_ROW, "completed", 1, ""),
    ],
)
def test_eurlex_reports_a_failed_search(monkeypatch, capsys, query, status, page, state, count, said):
    response = Mock(status_code=status, content=page.encode())
    if status != 200:
        response.raise_for_status.side_effect = RuntimeError(f"HTTP {status}")
    monkeypatch.setattr("requests.Session.post", lambda *args, **options: response)
    receipt, leg = _one("eurlex", query)
    assert (leg["status"], leg["result_count"]) == (state, count)
    assert said in " ".join(leg["diagnostics"])
    assert capsys.readouterr().out == ""
    if query == "GDPR":
        assert "32016R0679" in receipt["results"][0]["url"]


@pytest.mark.parametrize("source", ["hn", "github", "arxiv"])
def test_a_true_empty_answer_is_still_completed(monkeypatch, source):
    _http(
        monkeypatch,
        json=lambda: {"hits": [], "items": [], "incomplete_results": False},
        content=ATOM % b"",
    )
    receipt, leg = _one(source)

    assert (receipt["status"], leg["status"], leg["diagnostics"]) == ("no_results", "completed", [])


def test_incomplete_github_results_are_degraded(monkeypatch):
    item = {"full_name": "a/b", "html_url": "https://github.com/a/b", "private": False}
    _http(monkeypatch, json=lambda: {"incomplete_results": True, "items": [item]})
    receipt, leg = _one("github")

    assert (receipt["status"], leg["status"], leg["result_count"]) == ("partial", "degraded", 1)


@pytest.mark.parametrize("source", ["startpage", "ecosia"])
@pytest.mark.parametrize(
    ("page", "reason"),
    [
        # Startpage sent this one with HTTP 200 on 2026-12-30.
        ('<html><body><script id="anubis_challenge" type="application/json">{}</script>'
         "<p>Verifying your request...</p></body></html>", "captcha or browser check"),
        ('<html><body><main><form action="/sp/captcha"><div class="g-recaptcha"></div></form>'
         '<p><a href="https://help.example/">Help</a></p></main></body></html>',
         "captcha or browser check"),
        ("<html><body><p>captcha</p></body></html>", "blocked or empty, or its layout may have changed"),
    ],
)
def test_a_page_without_results_is_not_completed(monkeypatch, source, page, reason):
    _http(monkeypatch, text=page)
    receipt, leg = _one(source)

    assert (receipt["status"], leg["status"], receipt["results"]) == ("unavailable", "failed", [])
    assert reason in leg["diagnostics"][0]


HELP = '<a href="https://help.example/">Help</a>'
LAYOUTS = {
    "ecosia": '<article><a data-test-id="result-link" href="https://e.example/">A</a></article>',
    "startpage": '<div class="result"><a class="result-link" href="https://e.example/">A</a></div>',
}


@pytest.mark.parametrize("source", ["startpage", "ecosia"])
@pytest.mark.parametrize(
    "page",
    [
        f"<main><p>Verify that you are human. {HELP}</p></main>",
        f'<main><div class="captcha result"><p>{HELP}</p></div></main>',
        f'<div class="result__body"><form action="/captcha">{HELP}</form></div>',
        f'<div id="challenge-box"><article class="result">{HELP}</article></div>',
        f'<form id="captcha-form"></form><div class="result-note">{HELP}</div>',
        '<div class="captcha">' + LAYOUTS["ecosia"] + LAYOUTS["startpage"] + "</div>",
    ],
)
def test_links_on_a_challenge_page_are_not_results(monkeypatch, source, page):
    _http(monkeypatch, text=f"<html><body>{page}</body></html>")
    receipt, leg = _one(source)
    assert (receipt["status"], leg["status"], receipt["results"]) == ("unavailable", "failed", [])


@pytest.mark.parametrize("source", ["startpage", "ecosia"])
@pytest.mark.parametrize(
    "tag", ['form action="/search?q=captcha"', 'iframe src="/ad?q=challenge"',
            'form action="/search#captcha"'],
)
def test_a_query_about_captchas_is_not_a_challenge(monkeypatch, source, tag):
    _http(monkeypatch, text=f"<html><body><{tag}></{tag.split()[0]}></body></html>")
    _, leg = _one(source)
    assert "its layout may have changed" in leg["diagnostics"][0]
    _http(monkeypatch, text=f"<html><body><{tag}></{tag.split()[0]}>{LAYOUTS[source]}</body></html>")
    _, leg = _one(source)
    assert (leg["status"], leg["result_count"]) == ("completed", 1)


def test_real_results_next_to_a_captcha_widget_are_kept(monkeypatch):
    page = ('<html><body><div id="captcha-slot"></div><article>'
            '<a data-test-id="result-link" href="https://example.org/">A</a></article></body></html>')
    _http(monkeypatch, text=page)
    _, leg = _one("ecosia")

    assert (leg["status"], leg["result_count"]) == ("completed", 1)


def test_cached_results_say_so(monkeypatch):
    calls = []

    def text(self, query, **options):
        calls.append(query)
        return [{"title": "A", "href": "https://example.org/", "body": ""}]

    monkeypatch.setattr("ddgs.DDGS.text", text)
    before = datetime.now(timezone.utc)
    _, live = _one("ddg")
    _, cached = _one("ddg")

    assert calls == ["q"]
    assert (live["query_sent"], live["from_cache"], live["cached_at"]) == ("q", False, None)
    assert (cached["status"], cached["query_sent"], cached["from_cache"]) == ("completed", None, True)
    stored = datetime.fromisoformat(cached["cached_at"].replace("Z", "+00:00"))
    assert before <= stored <= datetime.now(timezone.utc)
    assert "engines" not in cached


@pytest.mark.parametrize("stored_at", ["NaN", '"soon"', "1e300", "null"])
def test_a_cache_entry_without_a_usable_time_is_ignored(tmp_path, stored_at):
    cache.put("ddgs", "q", ["kept"])
    (path,) = tmp_path.iterdir()
    entry = json.loads(path.read_text())
    path.write_text(json.dumps(entry).replace(json.dumps(entry["ts"]), stored_at))

    assert cache.get("ddgs", "q") is None


# --- Identity ------------------------------------------------------------------


@pytest.mark.parametrize("source", ["hn", "github", "arxiv", "github_deep", "semantic_scholar"])
def test_public_apis_are_told_who_is_calling(monkeypatch, source):
    asked = _http(monkeypatch, json=lambda: {"hits": [], "items": [], "data": []}, content=ATOM % b"")
    _one(source)

    headers = asked[0][1]["headers"]
    assert headers["User-Agent"].startswith("supersearch/")
    assert "Mozilla" not in headers["User-Agent"]
    assert not any(name.startswith("Sec-") for name in headers)


@pytest.mark.parametrize("source", ["startpage", "ecosia"])
@pytest.mark.parametrize("status", [403, 429, 503])
def test_a_blocked_page_is_asked_once(monkeypatch, source, status):
    asked = _http(monkeypatch, status, text="")
    _, leg = _one(source)

    assert len(asked) == 1
    assert leg["status"] == "failed" and str(status) in leg["diagnostics"][0]


# --- Private repositories -------------------------------------------------------


def _github_repo(name, **visibility):
    return {
        "full_name": f"acme/{name}", "name": name, "owner": {"login": "acme"},
        "html_url": f"https://github.com/acme/{name}", "description": f"{name} text", **visibility,
    }


@pytest.mark.parametrize("token", [None, "stub-token"])
@pytest.mark.parametrize("source", ["github", "github_deep"])
def test_private_repositories_never_reach_the_receipt(monkeypatch, source, token):
    if token:
        monkeypatch.setenv("GITHUB_TOKEN", token)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    repos = [
        _github_repo("secret-a", private=True, visibility="private"),
        _github_repo("secret-b"),  # Not marked either way.
        _github_repo("secret-c", private=False, visibility="internal"),
        _github_repo("open", private=False, visibility="public"),
    ]
    asked = []

    def get(url, **options):
        asked.append((url, options))
        if "/search/" in url:
            data = {"total_count": 4, "items": repos}
        elif url.endswith("/issues"):
            data = [{"title": "Issue", "html_url": "https://github.com/acme/open/issues/1"}]
        else:
            data = {"download_url": "https://example.org/readme"}
        return Mock(status_code=200, headers={}, json=lambda: data)

    monkeypatch.setattr("requests.get", get)
    receipt, leg = _one(source)

    assert "secret" not in json.dumps(receipt)
    assert not any("secret" in url for url, _ in asked)  # No details were fetched.
    assert receipt["results"] and all("/open" in row["url"] for row in receipt["results"])
    assert (leg["status"], "3" in leg["diagnostics"][0]) == ("degraded", True)
    # With a login, GitHub is also asked for public repositories only.
    assert leg["query_sent"] == asked[0][1]["params"]["q"] == ("q is:public" if token else "q")


@pytest.mark.parametrize("kind", ["code", "commits"])
def test_other_github_searches_skip_private_repositories(monkeypatch, kind):
    monkeypatch.setenv("GITHUB_TOKEN", "stub-token")
    items = [
        {"name": n, "html_url": f"https://github.com/acme/{n}", "repository": {"private": p}}
        for n, p in (("secret", True), ("open", False))
    ]
    _http(monkeypatch, json=lambda: {"items": items})
    assert [hit.title for hit in sources.GitHubSearch().search("q", kind=kind)] == ["open"]


def test_issue_searches_do_not_use_the_login(monkeypatch):
    # GitHub does not say whether an issue belongs to a private repository.
    monkeypatch.setenv("GITHUB_TOKEN", "stub-token")
    asked = _http(monkeypatch, json=lambda: {"items": []})
    sources.GitHubSearch().search("q", kind="issues")
    sources._source_map()["github_deep"]()._inner.search_issues("q")
    assert len(asked) == 2
    assert not any("Authorization" in options["headers"] for _, options in asked)


# --- Older receipts ------------------------------------------------------------


@pytest.mark.parametrize(
    "path", sorted((ROOT / "product_evaluation/results/live-final").glob("*.json")),
    ids=lambda path: path.name,
)
def test_receipts_saved_before_these_fields_stay_valid(path):
    receipt = json.loads(path.read_text())
    assert "query_sent" not in receipt["sources"][0]
    _validate(receipt)
    project_coverage(receipt)


def test_a_new_receipt_without_the_new_fields_looks_like_an_old_one(monkeypatch):
    # The upgrade notes tell users of a copied 0.13.2 schema to remove these fields.
    _http(monkeypatch, json=lambda: {"hits": [{"objectID": "1", "title": "t"}]})
    new, _ = _one("hn")
    for leg in new["sources"]:
        for field in ("query_sent", "from_cache", "cached_at", "engines"):
            leg.pop(field, None)
    old = json.loads((ROOT / "product_evaluation/results/live-final/Q2.serial.json").read_text())
    assert new["schema_version"] == old["schema_version"]
    for a, b in ((new, old), (new["sources"][0], old["sources"][0]),
                 (new["results"][0], old["results"][0]), (new["cache"], old["cache"])):
        assert a.keys() == b.keys()


def test_a_direct_search_without_a_receipt_still_works(monkeypatch):
    monkeypatch.setattr("ddgs.DDGS.text", lambda self, query, **options: [])
    assert DuckDuckGoSearch(use_cache=False).search("q") == []
