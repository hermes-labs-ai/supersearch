"""Error messages say what failed and leave the user's own settings out. No test uses the network."""

import json

import pytest
import requests

from supersearch import rerank, research, search_cli
from supersearch.diagnostics import error_text, report
from supersearch.scrapers import wayback
from supersearch.sources_ext import ssrn_lexology_source
from supersearch.verify import nli

VALUE = "ghp_FAKE"
ADDRESSES = [
    f"http://bob:{VALUE}@search.example",
    f"http://bob:{VALUE}%40x@search.example",
    f"http://bob:{VALUE}@x@search.example",
    f"http://bob:{VALUE}/x@search.example",
    f"http://bob:{VALUE}#x@search.example",
    f"http://bob:{VALUE} x@search.example",
    f"bob:{VALUE}@search.example",
    f"http://search.example/{VALUE}",
    f"http://search.example/?key={VALUE}&x=",
]


@pytest.fixture(autouse=True)
def refused(tmp_path, monkeypatch):
    """Every request that can be sent is answered with 403."""
    monkeypatch.setenv("SUPERSEARCH_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NETRC", str(tmp_path / "none"))
    for name in ("GITHUB_TOKEN", "SEARXNG_URL", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    sent = []

    def send(self, request, **options):
        sent.append(request)
        response = requests.Response()
        response.status_code, response.reason = 403, "Forbidden"
        response.url, response.request = request.url, request
        response._content, response._content_consumed = b"", True
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", send)
    return sent


def _search(capsys, source, *options):
    assert search_cli.main(["q", "--sources", source, "--deadline", "5", *options]) == 3
    captured = capsys.readouterr()
    assert VALUE not in captured.out + captured.err
    (leg,) = json.loads(captured.out)["sources"]
    assert leg["status"] == "failed"
    return leg["diagnostics"][0]


@pytest.mark.parametrize("source, scheme", [("github", "Bearer"), ("github_deep", "token")])
@pytest.mark.parametrize("token", [f"{VALUE}\n", f"ghp_\n{VALUE[4:]}", f" {VALUE}\r\n"])
def test_a_token_with_a_line_break_works(monkeypatch, capsys, refused, source, scheme, token):
    monkeypatch.setenv("GITHUB_TOKEN", token)
    assert "403" in _search(capsys, source)
    assert refused[0].headers["Authorization"] == f"{scheme} {VALUE}"


@pytest.mark.parametrize("source", ["github", "github_deep"])
def test_a_blank_token_is_no_token(monkeypatch, capsys, refused, source):
    monkeypatch.setenv("GITHUB_TOKEN", " \n")
    _search(capsys, source)
    assert "Authorization" not in refused[0].headers


@pytest.mark.parametrize("options", [(), ("--pretty",)])
@pytest.mark.parametrize("address", ADDRESSES)
def test_searxng_errors_leave_the_address_out(monkeypatch, capsys, address, options):
    monkeypatch.setenv("SEARXNG_URL", address)
    message = _search(capsys, "searxng", *options)
    assert message.startswith("SearXNG search error: ")
    assert message.endswith(". Check the address in SEARXNG_URL")


def test_searxng_errors_keep_the_status(monkeypatch, capsys):
    monkeypatch.setenv("SEARXNG_URL", ADDRESSES[0])
    assert "HTTP 403" in _search(capsys, "searxng")


@pytest.mark.parametrize("address", ADDRESSES)
def test_ollama_errors_leave_the_address_out(capsys, caplog, address):
    assert nli.probe_model(ollama_url=address) == "model_unavailable"
    assert nli.classify("a", "b", ollama_url=address, use_cache=False) == "NEUTRAL"
    assert rerank.LocalReranker(ollama_url=address)._embed("text") is None
    captured = capsys.readouterr()
    assert "Error embedding text with Ollama: " in captured.err
    assert "model probe failed" in caplog.text
    assert VALUE not in captured.out + captured.err + caplog.text


def test_a_malformed_proxy_address_is_not_quoted(monkeypatch, capsys):
    def fail(self, request, **options):  # What requests says about http://bob:VALUE/x@proxy.example
        raise requests.exceptions.InvalidURL(f"Failed to parse: 'bob:{VALUE}' is not a valid host or port")

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", fail)
    assert "Failed to parse" in _search(capsys, "hn")
    assert wayback.fetch_history("example.com")["error"] == "request failed: Failed to parse"


def test_a_failed_summary_does_not_quote_the_address(monkeypatch, caplog):
    def fail(*args, **options):
        raise ValueError(f"Invalid port: '{VALUE}'")

    monkeypatch.setattr(research, "summarize_with_ollama", fail)
    hit = ssrn_lexology_source.SearchResult("t", "https://e.example/", "s")
    assert research._summarize_safe("topic", [(hit, 1.0)]) == "_Summary unavailable: Invalid port_"
    assert VALUE not in caplog.text


def test_a_failed_web_search_does_not_quote_a_login(monkeypatch, capsys):
    def fail(*args, **options):
        raise RuntimeError(f"no answer from http://bob:{VALUE}@proxy.example/")

    monkeypatch.setattr(ssrn_lexology_source, "web_search", fail)
    (hit,) = ssrn_lexology_source.LexologySource().search("q")
    assert hit.snippet == "no answer from http://proxy.example/"
    assert VALUE not in capsys.readouterr().err


@pytest.mark.parametrize("text", [
    "403 Client Error: Forbidden for url: https://api.example/search?q=a@b.example",
    "See https://e.example/@user and mail a@b.example",
    "HTTP 503",
])
def test_other_text_stays_as_it_is(capsys, text):
    assert error_text(text) == text
    report(text)
    assert capsys.readouterr().err == text + "\n"
