"""``web``, the name that the table prints, is accepted wherever a source is named."""

import json

import pytest

from supersearch import batch, fanout_search, search_cli, sources
from supersearch.search import DuckDuckGoSearch, SearchResult


@pytest.fixture(autouse=True)
def web(monkeypatch):
    monkeypatch.setattr(
        DuckDuckGoSearch, "search", lambda *_a, **_k: [SearchResult("A title", "https://a.example/", "")]
    )


def _ddg(receipt):
    return [s["name"] for s in receipt["sources"]] == ["ddg"] and receipt["results"][0]["sources"] == ["ddg"]


def test_search_and_batch_take_web_and_write_ddg(capsys):
    assert search_cli.main(["q", "--sources", "web"]) == 0
    assert _ddg(json.loads(capsys.readouterr().out))
    assert batch.main(["q", "--sources", "web"]) == 0
    assert _ddg(json.loads(capsys.readouterr().out)["queries"][0]["receipt"])
    assert search_cli.main(["q", "--sources", "web", "--format", "table"]) == 0
    assert capsys.readouterr().out.startswith("web (ddg)     completed   1")


def test_python_callers_can_name_web():
    assert _ddg(fanout_search("q", sources=["web"]))
    assert _ddg(batch.batch_search(["q"], sources=["web"])["queries"][0]["receipt"])
    assert [r.sources for r in sources.search_all("q", sources=["web"])] == [["ddg"]]


def test_web_and_ddg_are_the_same_source():
    with pytest.raises(ValueError, match="duplicates"):
        fanout_search("q", sources=["web", "ddg"])


def test_search_all_asks_web_and_ddg_once(monkeypatch):
    asked, statuses = [], []
    monkeypatch.setattr(DuckDuckGoSearch, "search", lambda *_a, **_k: asked.append(1) or [])
    sources.search_all("q", sources=["web", "ddg"], source_statuses=statuses)
    assert len(asked) == 1 and [s["name"] for s in statuses] == ["ddg"]
