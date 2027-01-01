"""The rules that hold for every registered source. All HTTP is replaced.

A source that was refused, or whose answer cannot be read, is never ``completed``. A new
source must be added to one of the tables below, or the first test fails.
"""

import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from supersearch import fanout_search, mcp_server, product, search_cli, sources
from supersearch.receipt_coverage import project_coverage


def _qwant(rows):
    groups = [{"type": "web", "items": rows}] if rows else []
    return {"status": "success", "data": {"result": {"items": {"mainline": groups}}}}


GITHUB_ROW = {
    "full_name": "a/b", "name": "b", "owner": {"login": "a"}, "private": False,
    "html_url": "https://github.com/a/b",
}
JSON_SOURCES = {
    # source: (the answer that holds these rows, one good row)
    "hn": (lambda rows: {"hits": rows, "nbHits": len(rows)}, {"objectID": "1", "title": "t"}),
    "github": (lambda rows: {"items": rows, "total_count": len(rows)}, GITHUB_ROW),
    "github-issues": (lambda rows: {"items": rows, "total_count": len(rows)},
                      {"title": "t", "state": "open", "html_url": "https://github.com/a/b/issues/1"}),
    "github_deep": (lambda rows: {"items": rows, "total_count": len(rows)}, GITHUB_ROW),
    "semantic_scholar": (lambda rows: {"data": rows, "total": len(rows)}, {"paperId": "a", "title": "t"}),
    "searxng": (lambda rows: {"results": rows}, {"url": "https://e.example/", "title": "t"}),
    "marginalia": (lambda rows: {"results": rows}, {"url": "https://e.example/", "title": "t"}),
    "wiby": (lambda rows: {"results": rows}, {"URL": "https://e.example/", "Title": "t"}),
    "qwant": (_qwant, {"url": "https://e.example/", "title": "t"}),
}
ATOM = '<feed xmlns="http://www.w3.org/2005/Atom">%s</feed>'
CAPTCHA = '<html><body><form action="/captcha"><a href="https://h.example/">x</a></form></body></html>'
TEXT_SOURCES = {
    # source: (a refusal, nonsense, unreadable rows, one good row, a true empty answer or None)
    "arxiv": (
        ATOM % "<entry><id>http://arxiv.org/api/errors#x</id><summary>over quota</summary></entry>",
        "<html><body>x</body></html>", ATOM % "<entry/><entry><title>t</title></entry>",
        "<entry><id>http://arxiv.org/abs/1</id><title>t</title></entry>", ATOM % "",
    ),
    "ecosia": (CAPTCHA, "<html></html>", "<article><a data-test-id='result-link'>x</a></article>",
               None, None),
    "startpage": (CAPTCHA, "<html></html>", "<div class='result'><a>x</a></div>", None, None),
}
WEB_SOURCES = {"ddg", "twitter", "x", "lexology"}
UNAVAILABLE = {"ssrn", "opencorp", "edgar", "eurlex"}


def test_every_registered_source_is_covered_here():
    tables = [set(JSON_SOURCES), set(TEXT_SOURCES), WEB_SOURCES, UNAVAILABLE]
    assert sum(map(len, tables)) == len(set().union(*tables))
    assert set().union(*tables) == set(product.available_sources())


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERSEARCH_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(sources, "_ARXIV_LAST_REQUEST", None)
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def _answer(monkeypatch, body):
    text = body if isinstance(body, str) else json.dumps(body)

    def reply(*args, **options):
        url = next(a for a in args if isinstance(a, str) and a.startswith("http"))
        details = "/repos/" in url  # github_deep asks for these after its search.
        issue = [{"title": "t", "html_url": "https://github.com/a/b/issues/1"}]
        return Mock(status_code=200, headers={}, text=text, content=text.encode(),
                    json=lambda: issue if details else body)

    monkeypatch.setattr("requests.get", reply)
    monkeypatch.setattr("requests.sessions.Session.request", reply)
    monkeypatch.setattr(
        "supersearch.sources_ext.corp_signal_source.urlopen",
        lambda *args, **options: io.BytesIO(text.encode()), raising=False,
    )


def _web(monkeypatch, status, hits):
    """A ddgs with one engine."""
    client = SimpleNamespace(request=lambda *args, **options: SimpleNamespace(status_code=status))

    class Engine:
        name = "brave"
        http_client = SimpleNamespace(client=client, request=client.request)

        def search(self, query):
            self.http_client.client.request("GET", query)
            return hits

    class Ddgs:
        def _get_engines(self, category, backend):
            return [Engine()]

        def text(self, query, *, max_results, **options):
            return [hit for engine in self._get_engines("text", "auto") for hit in engine.search(query)]

    for module in ("ddgs", "supersearch.search", "supersearch.sources_ext.ssrn_lexology_source"):
        monkeypatch.setattr(f"{module}.DDGS", lambda **options: Ddgs())


def _search(source, **options):
    receipt = fanout_search("q", sources=[source], deadline_seconds=5, **options)
    project_coverage(receipt)  # Status and counts agree with each other.
    for leg in receipt["sources"]:  # In every test here. The comparison tools reject anything else.
        assert leg["result_count"] or leg["status"] != "degraded"
    return receipt, receipt["sources"][0]


@pytest.mark.parametrize("case", ["refused", "nonsense", "unreadable"])
@pytest.mark.parametrize("source", product.available_sources())
def test_no_source_is_completed_without_a_readable_answer(monkeypatch, source, case):
    if source in WEB_SOURCES:
        _web(monkeypatch, *{"refused": (403, []), "nonsense": (200, []), "unreadable": (200, [{}, {}])}[case])
    elif source in JSON_SOURCES:
        wrap, _ = JSON_SOURCES[source]
        _answer(monkeypatch, {"refused": {**wrap([]), "error": "over quota"}, "nonsense": {},
                              "unreadable": wrap([{}, {}])}[case])
    elif source in TEXT_SOURCES:
        _answer(monkeypatch, TEXT_SOURCES[source][("refused", "nonsense", "unreadable").index(case)])
    receipt, leg = _search(source)

    assert (receipt["status"], receipt["results"]) == ("unavailable", [])
    assert (leg["status"], leg["result_count"]) == ("failed", 0)
    assert leg["diagnostics"] and all(leg["diagnostics"])
    if case == "unreadable" and source not in UNAVAILABLE | {"ecosia", "startpage"}:
        assert "2 result(s)" in " ".join(leg["diagnostics"])


@pytest.mark.parametrize("source", sorted({*JSON_SOURCES, "arxiv"}))
def test_a_true_empty_answer_is_completed(monkeypatch, source):
    empty = JSON_SOURCES[source][0]([]) if source in JSON_SOURCES else TEXT_SOURCES[source][4]
    _answer(monkeypatch, empty)
    receipt, leg = _search(source)
    assert (receipt["status"], leg["status"], leg["diagnostics"]) == ("no_results", "completed", [])


REFUSALS = [  # Each has a structural sign: an error field, success false or a failing status.
    {"error": "over quota"},
    {"error": {"code": 7}},
    {"errors": [{"text": "over quota"}]},
    {"error_message": "over quota"},
    {"success": True, "error": "over quota"},
    {"error_code": 24},
    {"status": "error"},
    {"status": 403},
    {"code": "429"},
    {"success": False},
    {"ok": False},
]


@pytest.mark.parametrize("refusal", REFUSALS, ids=json.dumps)
@pytest.mark.parametrize("source", sorted(JSON_SOURCES))
def test_an_error_next_to_an_empty_list_is_failed(monkeypatch, source, refusal):
    wrap, _ = JSON_SOURCES[source]
    _answer(monkeypatch, {**wrap([]), **refusal, "message": "Come back at noon", "detail": "Or at one"})
    _, leg = _search(source)
    assert (leg["status"], leg["result_count"]) == ("failed", 0)
    for word in ("error", '"Come back at noon" (untrusted', '"Or at one" (untrusted'):
        assert word in leg["diagnostics"][0]


NOTHING_SAID = [
    {"success": True, "status": 200, "message": "OK"},
    {"message": "Success", "detail": " ok "},
    {"message": None, "detail": ""},
    {"message": "\x00\u202e\n"},
    {"code": 200, "error": None, "errors": [], "error_message": "", "error_code": 0},
]


@pytest.mark.parametrize("fields", NOTHING_SAID, ids=json.dumps)
@pytest.mark.parametrize("source", sorted(JSON_SOURCES))
def test_an_answer_that_says_nothing_more_is_completed(monkeypatch, source, fields):
    wrap, row = JSON_SOURCES[source]
    for rows, status in (([], "no_results"), ([row], "ok")):
        _answer(monkeypatch, {**wrap(rows), **fields})
        receipt, leg = _search(source, max_per_source=1)
        assert (receipt["status"], leg["status"], leg["diagnostics"]) == (status, "completed", [])
        assert leg["result_count"] == len(rows)


# SuperSearch does not judge what these mean. The first four are refusals or sound like one.
TEXTS = [
    "Search failed", "Request blocked", "No CAPTCHA required", "Results for: captcha rate limit exceeded",
    "Too Many Requests", "Forbidden", "Try our new API version", "q",  # The last one is the query.
]


@pytest.mark.parametrize("worked", [{}, {"success": True, "status": 200}], ids=json.dumps)
@pytest.mark.parametrize("field", ["message", "detail"])
@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("source", sorted(JSON_SOURCES))
def test_any_other_text_is_quoted_and_not_judged(monkeypatch, source, text, field, worked):
    wrap, row = JSON_SOURCES[source]
    _answer(monkeypatch, {**wrap([]), **worked, field: text})
    receipt, leg = _search(source)
    assert (receipt["status"], leg["status"], leg["result_count"]) == ("unavailable", "failed", 0)
    assert leg["diagnostics"] == [
        f'no results, and the source sent this message: "{text}" (untrusted text from the service)'
    ]

    _answer(monkeypatch, {**wrap([row]), **worked, field: text})
    receipt, leg = _search(source, max_per_source=1)
    assert (receipt["status"], leg["status"], leg["result_count"]) == ("ok", "completed", 1)
    assert leg["diagnostics"] == [
        f'note: answered with results and this message: "{text}" (untrusted text from the service)'
    ]


@pytest.mark.parametrize("source", sorted(JSON_SOURCES))
def test_both_fields_are_read(monkeypatch, source):
    _answer(monkeypatch, {**JSON_SOURCES[source][0]([]), "message": "OK", "detail": "Request blocked"})
    assert '"Request blocked"' in _search(source)[1]["diagnostics"][0]
    _answer(monkeypatch, {**JSON_SOURCES[source][0]([]), "message": "One", "detail": {"why": "Two"}})
    _, leg = _search(source)
    assert leg["status"] == "failed"
    assert ["One" in leg["diagnostics"][0], "Two" in leg["diagnostics"][1]] == [True, True]


@pytest.mark.parametrize("field", ["message", "error"])
def test_quoted_text_is_short_and_has_no_control_characters(monkeypatch, field):
    _answer(monkeypatch, {**JSON_SOURCES["hn"][0]([]), field: 'a"\x1b\n\u202e\u2028b' + "c" * 5000})
    (line,) = _search("hn")[1]["diagnostics"]
    assert len(line) < 400 and line.isprintable()
    assert "b" + "c" * 190 in line


def test_a_message_does_not_hide_a_structural_problem(monkeypatch):
    wrap, row = JSON_SOURCES["hn"]
    _answer(monkeypatch, {**wrap([row, {}]), "message": "Hello"})
    _, leg = _search("hn", max_per_source=2)
    assert leg["status"] == "degraded" and len(leg["diagnostics"]) == 2
    _answer(monkeypatch, {**wrap([{}]), "message": "Hello"})
    assert _search("hn")[1]["status"] == "failed"


def test_a_message_is_not_lost_without_a_receipt(monkeypatch, capsys):
    _answer(monkeypatch, {**JSON_SOURCES["hn"][0]([]), "message": "Request blocked"})
    assert sources.HackerNewsSearch().search("q") == []
    assert '"Request blocked"' in capsys.readouterr().err


def test_an_error_deeper_in_the_answer_counts_too(monkeypatch):
    body = _qwant([])
    body["data"]["error_code"] = 27
    _answer(monkeypatch, body)
    assert _search("qwant")[1]["status"] == "failed"


@pytest.mark.parametrize("source", sorted(JSON_SOURCES))
def test_every_structural_failure_quotes_the_message(monkeypatch, source):
    wrap, row = JSON_SOURCES[source]
    text = "Come\x1b\nback" + "k" * 5000
    quote = f'"Come back{"k" * 191}" (untrusted text from the service)'
    bodies = [{}, {"error": "x"}, {**wrap([]), "status": 500}, {**wrap([row]), "success": False}]
    if source in ("hn", "github", "github-issues", "github_deep", "semantic_scholar"):
        bodies.append({**wrap([]), {"hn": "nbHits", "semantic_scholar": "total"}.get(source, "total_count"): 7})
    for body in bodies:
        for field in ("message", "detail"):
            _answer(monkeypatch, {**body, field: text})
            _, leg = _search(source, max_per_source=1)
            assert leg["status"] in ("failed", "degraded")
            assert quote in leg["diagnostics"][0] and "k" * 193 not in leg["diagnostics"][0]


def test_semantic_scholar_must_send_its_list_even_without_matches(monkeypatch):
    # Its documentation: "Returns with total=0, offset=0, and data is a list of 0 papers."
    _answer(monkeypatch, {"total": 0, "offset": 0, "data": []})
    assert _search("semantic_scholar")[1]["status"] == "completed"
    for answer in ({}, {"offset": 0}, {"message": "Too Many Requests"}, {"code": "429"}):
        _answer(monkeypatch, {"total": 0, **answer})
        assert _search("semantic_scholar")[1]["status"] == "failed"


@pytest.mark.parametrize("source", sorted(JSON_SOURCES))
def test_an_error_next_to_results_is_degraded(monkeypatch, source):
    wrap, row = JSON_SOURCES[source]
    _answer(monkeypatch, {**wrap([row]), "error": "over quota"})
    _, leg = _search(source, max_per_source=1)
    assert (leg["status"], leg["result_count"]) == ("degraded", 1)
    assert "over quota" in leg["diagnostics"][0]


@pytest.mark.parametrize("source", sorted({*JSON_SOURCES, *TEXT_SOURCES, *WEB_SOURCES} - {"ecosia", "startpage"}))
def test_unreadable_rows_are_counted_next_to_good_ones(monkeypatch, source):
    if source in WEB_SOURCES:
        link = "https://x.com/a/status/1"
        _web(monkeypatch, 200, [{}, {"title": "t", "href": link, "body": ""}, {"title": "t"}])
    elif source in JSON_SOURCES:
        wrap, row = JSON_SOURCES[source]
        _answer(monkeypatch, wrap([None, row, {"title": 7}]))
    else:
        _answer(monkeypatch, ATOM % f"<entry/>{TEXT_SOURCES[source][3]}<entry/>")
    _, leg = _search(source, max_per_source=3)
    assert leg["status"] == "degraded" and leg["result_count"] >= 1
    assert "2 result(s)" in " ".join(leg["diagnostics"])


def test_qwant_counts_groups_it_cannot_read(monkeypatch):
    body = _qwant([{"url": "https://e.example/"}])
    body["data"]["result"]["items"]["mainline"] += [{}, {"type": "web"}, {"type": "images"}, None]
    _answer(monkeypatch, body)
    _, leg = _search("qwant", max_per_source=5)
    assert (leg["status"], leg["result_count"]) == ("degraded", 1)
    assert "3 result(s)" in leg["diagnostics"][0]


@pytest.mark.parametrize(
    ("source", "row"),
    [
        ("semantic_scholar", {"paperId": "a", "authors": None, "abstract": None}),
        ("semantic_scholar", {"paperId": "a", "authors": [{"name": None}]}),
        ("hn", {"objectID": "1", "title": None, "comment_text": None}),
    ],
)
def test_a_missing_detail_does_not_cost_the_result(monkeypatch, source, row):
    _answer(monkeypatch, JSON_SOURCES[source][0]([row]))
    _, leg = _search(source)
    assert (leg["status"], leg["result_count"]) == ("completed", 1)


# --- Sources that cannot work ---------------------------------------------------


@pytest.mark.parametrize("source", sorted(UNAVAILABLE))
def test_an_unavailable_source_says_why_and_sends_nothing(monkeypatch, capsys, source):
    refuse = Mock(side_effect=AssertionError("a request was sent"))
    for name in ("requests.get", "requests.sessions.Session.request", "urllib.request.urlopen"):
        monkeypatch.setattr(name, refuse)
    code = search_cli.main(["q", "--sources", source])
    leg = json.loads(capsys.readouterr().out)["sources"][0]

    assert code == 3
    assert (leg["status"], leg["query_sent"]) == ("failed", None)
    assert leg["diagnostics"] == [f"{source} is unavailable: {product.unavailable_sources()[source]}"]
    refuse.assert_not_called()


def test_the_command_line_lists_unavailable_sources_apart(capsys):
    assert search_cli.main(["--list-sources"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["sources"] == product.available_sources()  # As before, so that scripts still work.
    assert set(listed["unavailable"]) == UNAVAILABLE


def test_the_mcp_tool_offers_only_public_sources_that_work():
    offered = mcp_server.input_schema()["properties"]["sources"]["items"]["enum"]  # web is another name for ddg
    assert set(offered) - {"web"} == set(product.available_sources()) - UNAVAILABLE - {"searxng"}
