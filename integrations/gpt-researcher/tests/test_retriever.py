"""Exercise the installed wheel through the real host and SDK, with offline HTTP."""

import asyncio
from importlib.metadata import PackageNotFoundError
import json
import logging
import os
import subprocess
import sys

import pytest
from gpt_researcher import GPTResearcher
from gpt_researcher.actions.retriever import get_retriever

from gpt_researcher_supersearch import retriever
from gpt_researcher_supersearch.retriever import SuperSearch

GITHUB = "https://github.com/org/repo"
HN = "https://news.ycombinator.com/item?id=42"
QUERY = "How does SQLite extension loading work today"

# Install the transport fixture inside the same isolated worker used in production.
_OFFLINE = """
import os
import requests
import responses
import threading
from urllib.parse import parse_qs, urlsplit
from gpt_researcher_supersearch._worker import main

assert "GITHUB_TOKEN" not in os.environ and os.environ["NETRC"] == os.devnull
with responses.RequestsMock() as http:
    for url, data, status in fixtures:
        if status == "stall":
            send = requests.Session.send

            def blocked(session, request, **kwargs):
                if request.url.startswith(url):
                    threading.Event().wait()
                return send(session, request, **kwargs)

            requests.Session.send = blocked
        else:
            http.get(url, json=data, status=status)
    main()
    for call in http.calls:
        assert "Authorization" not in call.request.headers
        url = urlsplit(call.request.url)
        params = parse_qs(url.query)
        if url.hostname == "api.github.com":
            assert params == {"q": ["SQLite extension loading work"], "per_page": [limit]}
        else:
            assert url.hostname == "hn.algolia.com"
            assert params == {"query": ["SQLite extension loading work today"],
                              "hitsPerPage": [limit], "tags": ["story"]}
"""


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("SUPERSEARCH_PUBLIC_QUERIES", "1")
    fixtures = {
        "github": (
            "https://api.github.com/search/repositories",
            {"items": [{"html_url": GITHUB, "description": "library", "private": False}]},
            200,
        ),
        "hn": ("https://hn.algolia.com/api/v1/search", {"hits": [{"objectID": "42"}]}, 200),
    }
    run = subprocess.run

    def launch(command, **kwargs):
        assert command == [sys.executable, "-I", "-m", "gpt_researcher_supersearch._worker"]
        assert kwargs["timeout"] == 10
        assert kwargs["env"] == {"NETRC": os.devnull}
        requested = json.loads(kwargs["input"])
        assert requested["query"] == QUERY
        assert 0 < requested["limit"] <= 10
        selected = [fixtures[name] for name in requested["sources"]]
        setup = f"fixtures = {selected!r}\nlimit = {str(requested['limit'])!r}\n"
        return run(command[:2] + ["-c", setup + _OFFLINE], **kwargs)

    monkeypatch.setattr(subprocess, "run", launch)
    return fixtures


def test_real_host_selection_and_search(monkeypatch, caplog):
    monkeypatch.delenv("RETRIEVER", raising=False)
    assert SuperSearch not in GPTResearcher(query=QUERY, verbose=False).retrievers
    assert get_retriever("supersearch") is SuperSearch
    monkeypatch.setenv("RETRIEVER", "supersearch")
    agent = GPTResearcher(query=QUERY, verbose=False)
    assert agent.retrievers == [SuperSearch]
    conductor = agent.research_conductor
    with caplog.at_level(logging.INFO, logger=retriever.__name__):
        hits = asyncio.run(conductor._get_initial_search_results(QUERY))
    assert [hit["href"] for hit in hits] == [GITHUB, HN]
    assert [hit["sources"] for hit in hits] == [["github"], ["hn"]]
    assert all("raw_content" not in hit for hit in hits)
    assert "completed" in caplog.text
    urls, content = asyncio.run(conductor._search_relevant_source_urls(QUERY, initial_results=hits))
    assert set(urls) == {GITHUB, HN} and not content
    assert asyncio.run(conductor._get_initial_search_results(QUERY, ["github.com"])) == hits[:1]


def test_quick_search_requires_domains_on_the_call(monkeypatch):
    monkeypatch.setenv("RETRIEVER", "supersearch")
    agent = GPTResearcher(query=QUERY, query_domains=["github.com"], verbose=False)
    assert agent.retrievers == [SuperSearch]
    # GPT Researcher 0.17.0 omits the agent filter on a bare quick_search.
    assert [r["href"] for r in asyncio.run(agent.quick_search(QUERY))] == [GITHUB, HN]
    for domain, expected in (
        ("github.com", [GITHUB]),
        ("news.ycombinator.com", [HN]),
        ("unsupported.invalid", []),
    ):
        hits = asyncio.run(agent.quick_search(QUERY, query_domains=[domain]))
        assert [row["href"] for row in hits] == expected


def test_interleave_cap_dedupe_and_preview(offline):
    _, data, _ = offline["github"]
    data["items"] = [
        {
            "html_url": GITHUB,
            "full_name": "One\n\u202e<script>",
            "description": "<ignore>\n" + "a" * 1000,
            "private": False,
        },
        {"html_url": GITHUB, "private": False},
    ] + [{"html_url": GITHUB + str(i), "private": False} for i in range(12)]
    provider = SuperSearch(QUERY)
    hits = provider.search(max_results=100)
    assert len(hits) == len({r["href"] for r in hits}) == 10
    assert [row["href"] for row in hits[:2]] == [GITHUB, HN]
    assert hits[0]["title"] == "One &lt;script&gt;"
    assert hits[0]["body"].startswith("Untrusted github preview:")
    assert "<" not in hits[0]["body"] and len(hits[0]["body"]) <= 400
    assert provider.search(max_results=1) == hits[:1]


def test_private_repository_is_not_returned(offline):
    # Since SuperSearch 0.14.0 only repositories marked as public are returned.
    _, data, _ = offline["github"]
    data["items"].append({"html_url": GITHUB + "-private", "private": True})
    assert [row["href"] for row in SuperSearch(QUERY, ["github.com"]).search()] == [GITHUB]


def test_invalid_links_cannot_escape_domain_filter(offline):
    _, data, _ = offline["github"]
    data["items"] = [
        {"html_url": url, "private": False}
        for url in (
            "https://github.com.evil.invalid/a/b",
            "https://github.com@evil.invalid/a/b",
            "https://github.com/a/..",
            "https://github.com/a/b?x",
            "http://localhost",
            HN,
        )
    ]
    provider = SuperSearch(QUERY, ["GitHub.com."])
    assert provider.search() == []
    assert provider.coverage["status"] == "unavailable"
    assert provider.coverage["sdk_status"] == "ok" and provider.coverage["rejected"] == 6
    assert [row["href"] for row in SuperSearch(QUERY, ["ycombinator.com"]).search()] == [HN]


@pytest.mark.parametrize(
    "domains", [["other.com"], ["com"], ["github.com.evil"], [""], "github.com"]
)
def test_unsupported_domains_do_not_search(domains):
    provider = SuperSearch(QUERY, domains)
    assert provider.search() == [] and provider.coverage["status"] == "unsupported_domains"


@pytest.mark.parametrize("query,limit", [(" ", 3), ("x" * 257, 7), (QUERY, 0), (QUERY, True)])
def test_invalid_inputs_do_not_search(query, limit):
    provider = SuperSearch(query)
    assert provider.search(limit) == [] and provider.coverage["status"] == "invalid_input"


def test_no_opt_in_and_missing_dependencies(monkeypatch):
    monkeypatch.delenv("SUPERSEARCH_PUBLIC_QUERIES")
    provider = SuperSearch(QUERY)
    assert provider.search() == [] and provider.coverage["status"] == "disabled"
    monkeypatch.setenv("SUPERSEARCH_PUBLIC_QUERIES", "1")
    monkeypatch.setattr(retriever, "version", lambda name: "0.0")
    assert provider.search() == [] and provider.coverage["status"] == "unsupported_version"

    def unavailable(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(retriever, "version", unavailable)
    assert provider.search() == [] and provider.coverage["status"] == "missing_dependency"


def test_outage_partial_empty_and_log_privacy(offline, caplog):
    github, hn = offline["github"][0], offline["hn"][0]
    offline["github"] = github, {}, 429
    provider = SuperSearch(QUERY)
    assert [hit["href"] for hit in provider.search()] == [HN]
    assert provider.coverage["status"] == "partial"
    assert [item["status"] for item in provider.coverage["sources"]] == ["failed", "completed"]
    offline["hn"] = hn, [], 200  # malformed response
    assert provider.search() == [] and provider.coverage["status"] == "unavailable"
    assert "partial" in caplog.text and "failed" in caplog.text
    assert "SQLite" not in caplog.text and "https://" not in caplog.text
    offline["github"], offline["hn"] = (github, {"items": []}, 200), (hn, {"hits": []}, 200)
    assert provider.search() == [] and provider.coverage["status"] == "no_results"


def test_sdk_deadline_keeps_completed_hits(offline):
    offline["hn"] = offline["hn"][0], None, "stall"
    provider = SuperSearch(QUERY)
    assert [row["href"] for row in provider.search()] == [GITHUB]
    assert provider.coverage["status"] == "partial"
    assert provider.coverage["sources"][1]["status"] == "timed_out"


def test_worker_deadline(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("worker", 10)

    monkeypatch.setattr(subprocess, "run", timeout)
    provider = SuperSearch(QUERY)
    assert provider.search() == [] and provider.coverage["status"] == "timed_out"
