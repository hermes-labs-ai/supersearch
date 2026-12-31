"""No login reaches a request that could then show something private. The transport is replaced,
so the redirect and ``.netrc`` handling of ``requests`` is the real one."""

import io
import json

import pytest
import requests

from supersearch import fanout_search, sources
from supersearch.scrapers import huggingface_model
from supersearch.search import DuckDuckGoSearch

API = "https://api.github.com"
REPO = {
    "full_name": "acme/wanderer", "name": "wanderer", "owner": {"login": "acme"},
    "html_url": "https://github.com/acme/wanderer", "private": False, "visibility": "public",
}
ISSUES = [{"title": "secret issue", "body": "secret text", "html_url": "https://github.com/acme/moved/issues/1"}]
README = {"download_url": "https://raw.githubusercontent.com/acme/moved/main/secret.md"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERSEARCH_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("NETRC", str(tmp_path / "none"))
    monkeypatch.setattr("time.sleep", lambda seconds: None)


@pytest.fixture(params=["GITHUB_TOKEN", "netrc", "both"])
def login(request, tmp_path, monkeypatch):
    """Every way in which a GitHub login can be found."""
    if request.param != "netrc":
        monkeypatch.setenv("GITHUB_TOKEN", "env-token")
    if request.param != "GITHUB_TOKEN":
        _netrc(tmp_path, monkeypatch)
    return request.param


def _netrc(tmp_path, monkeypatch):
    path = tmp_path / "netrc"
    path.write_text("default login me password netrc-token\n")
    path.chmod(0o600)
    monkeypatch.setenv("NETRC", str(path))


def _network(monkeypatch, answer):
    """``answer(request)`` gives a status, and a body or the address of a redirect."""
    sent = []

    def send(self, request, **options):
        sent.append(request)
        status, body = answer(request)
        response = requests.Response()
        response.status_code, response.url, response.request = status, request.url, request
        response.raw = io.BytesIO()
        if status in (301, 302, 307):
            response.headers["Location"], body = body, {"message": "Moved Permanently"}
        if status == 403:
            response.headers["X-RateLimit-Remaining"] = "0"
        response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
        response._content_consumed = True
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", send)
    return sent


def _logged_in(request):
    return "Authorization" in request.headers


def _deep(**options):
    receipt = fanout_search("q", sources=["github_deep"], deadline_seconds=5, **options)
    return receipt, receipt["sources"][0]


@pytest.mark.parametrize("moved", [False, True])
def test_a_repository_that_turned_private_after_the_search_stays_out(monkeypatch, login, moved):
    def answer(request):
        if "/search/" in request.url:
            return 200, {"total_count": 1, "items": [REPO]}
        if moved and "/repos/" in request.url:
            return 301, f"{API}/repositories/1/{request.url.split('?')[0].rsplit('/', 1)[1]}"
        if not _logged_in(request):
            return 404, {"message": "Not Found"}
        return 200, ISSUES if "issues" in request.url else README

    sent = _network(monkeypatch, answer)
    receipt, leg = _deep()

    assert "secret" not in json.dumps(receipt)
    assert "wanderer" not in json.dumps(receipt)  # Its name is not public any more either.
    assert not any(_logged_in(request) for request in sent if "/search/" not in request.url)
    assert (leg["status"], leg["result_count"]) == ("failed", 0)
    assert ("redirect" in leg["diagnostics"][0]) == moved


@pytest.mark.parametrize("path", ["issues", "readme"])
def test_details_behind_a_redirect_are_left_out_even_if_public(monkeypatch, path):
    def answer(request):
        if "/search/" in request.url:
            return 200, {"total_count": 1, "items": [REPO]}
        name = request.url.split("?")[0].rsplit("/", 1)[1]
        if name == path:
            return 301, f"{API}/repositories/1/{path}"
        return 200, ISSUES if name == "issues" else README

    sent = _network(monkeypatch, answer)
    _, leg = _deep()
    assert not any("/repositories/1/" in request.url for request in sent)
    assert "redirect" in leg["diagnostics"][0]


@pytest.mark.parametrize(("allowed", "state"), [(0, "failed"), (1, "degraded")])
def test_the_limit_without_a_login_is_named(monkeypatch, login, allowed, state):
    asked = []

    def answer(request):
        if "/search/" in request.url:
            return 200, {"total_count": 3, "items": [REPO] * 3}
        asked.append(request.url)
        return (200, ISSUES) if len(asked) <= allowed else (403, {"message": "rate limit"})

    _network(monkeypatch, answer)
    _, leg = _deep(max_per_source=5)
    assert (leg["status"], leg["result_count"]) == (state, allowed)
    assert "limit for requests without a login" in " ".join(leg["diagnostics"])
    assert len(asked) == allowed + 1  # It stops there.


def test_no_more_details_are_fetched_than_are_returned(monkeypatch):
    def answer(request):
        if "/search/" in request.url:
            return 200, {"total_count": 3, "items": [REPO] * 3}
        return 200, ISSUES * 5

    sent = _network(monkeypatch, answer)
    _, leg = _deep(max_per_source=3)
    assert (leg["status"], leg["result_count"], len(sent)) == ("completed", 3, 2)


@pytest.mark.parametrize("answer", [{}, [], None, {"message": "gone"}, {"download_url": None}])
def test_a_readme_is_not_made_up(monkeypatch, answer):
    def reply(request):
        if "/search/" in request.url:
            return 200, {"total_count": 1, "items": [REPO]}
        return 200, [] if "issues" in request.url else answer

    _network(monkeypatch, reply)
    receipt, leg = _deep()
    assert (receipt["results"], leg["status"]) == ([], "failed")
    assert "README" in leg["diagnostics"][0]


@pytest.mark.parametrize("kind", ["repositories", "issues", "code", "commits"])
def test_a_github_search_uses_only_the_token_it_was_given(monkeypatch, login, kind):
    sent = _network(monkeypatch, lambda request: (200, {"total_count": 0, "items": []}))
    sources.GitHubSearch().search("q", kind=kind)
    expected = None if kind == "issues" or login == "netrc" else "Bearer env-token"
    assert [request.headers.get("Authorization") for request in sent] == [expected]


@pytest.mark.parametrize("source", ["github", "github_deep"])
def test_a_github_search_is_not_redirected(monkeypatch, login, source):
    sent = _network(monkeypatch, lambda request: (301, f"{API}/elsewhere"))
    receipt = fanout_search("q", sources=[source], deadline_seconds=5)
    assert len(sent) == 1
    assert receipt["sources"][0]["status"] == "failed"


def test_other_deep_requests_use_no_login(monkeypatch, login):
    sent = _network(monkeypatch, lambda request: (301, f"{API}/elsewhere"))
    deep = sources._source_map()["github_deep"]()._inner
    deep.search_issues("q")
    assert "Error" in deep.fetch("https://github.com/acme/moved")
    assert len(sent) == 2 and not any(map(_logged_in, sent))


def test_a_fetched_page_never_gets_a_stored_login(tmp_path, monkeypatch):
    _netrc(tmp_path, monkeypatch)

    def answer(request):
        if "start" in request.url:
            return 302, "https://github.com/acme/moved"
        return 200, b"<html><body>page</body></html>"

    sent = _network(monkeypatch, answer)
    assert DuckDuckGoSearch(use_cache=False).fetch_content("https://start.example/") == "page"
    assert len(sent) == 2 and not any(map(_logged_in, sent))


def test_a_model_page_never_gets_a_stored_login(tmp_path, monkeypatch):
    _netrc(tmp_path, monkeypatch)

    def answer(request):
        if "/old" in request.url:
            return 307, request.url.replace("/old", "/new")
        return 200, {"author": "acme"}

    sent = _network(monkeypatch, answer)
    assert huggingface_model.fetch("acme/old")["author"] == "acme"
    assert len(sent) == 4 and not any(map(_logged_in, sent))
