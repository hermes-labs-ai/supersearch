"""Tests for the CLI entry point and formatters in supersearch.__main__."""

import subprocess
import sys

import pytest

import supersearch.__main__ as cli
from supersearch.__main__ import format_markdown, format_result, main
from supersearch import __version__, product, sources, sources_ext
from supersearch.search import DuckDuckGoSearch, SearchResult


def test_root_version_exits_without_starting_a_legacy_search(monkeypatch, capsys):
    def unexpected_search(*_args, **_kwargs):
        raise AssertionError("--version must not start a search")

    monkeypatch.setattr(cli.DuckDuckGoSearch, "search", unexpected_search)
    monkeypatch.setattr(sys, "argv", ["supersearch", "--version"])

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == __version__


def test_format_result_surfaces_provenance():
    r = SearchResult(title="T", url="https://x/1", snippet="s", sources=["ddg", "qwant"])
    out = format_result((r, 0.5), index=1)
    assert out["sources"] == ["ddg", "qwant"]
    assert out["rank"] == 1
    assert out["relevance_score"] == 0.5


def test_format_result_omits_sources_when_empty():
    r = SearchResult(title="T", url="https://x/1", snippet="s")
    out = format_result((r, 0.3), index=2)
    assert "sources" not in out


def test_format_markdown_renders_header_and_results():
    output = {
        "query": "test query",
        "total_results": 2,
        "summary": "A summary.",
        "results": [
            {
                "rank": 1,
                "relevance_score": 0.91,
                "title": "Title One",
                "url": "https://ex/1",
                "snippet": "Body one.",
                "sources": ["ddg", "qwant"],
            },
            {
                "rank": 2,
                "relevance_score": 0.42,
                "title": "Title Two",
                "url": "https://ex/2",
                "snippet": "Body two.",
            },
        ],
    }
    md = format_markdown(output)
    assert "# SuperSearch — test query" in md
    assert "## Summary" in md
    assert "A summary." in md
    assert "[Title One](https://ex/1)" in md
    assert "via ddg, qwant" in md  # provenance surfaced
    assert "> Body one." in md
    assert "[Title Two](https://ex/2)" in md


def test_format_markdown_handles_no_summary_or_extractions():
    output = {
        "query": "q",
        "total_results": 0,
        "results": [],
    }
    md = format_markdown(output)
    assert "# SuperSearch — q" in md
    # No Summary section when empty
    assert "## Summary" not in md


def test_format_markdown_renders_deep_extractions():
    output = {
        "query": "q",
        "total_results": 1,
        "results": [{"rank": 1, "relevance_score": 0.5, "title": "T", "url": "https://x/1", "snippet": "s"}],
        "deep_extractions": [
            {"title": "T", "url": "https://x/1", "extraction": "Key fact from page."}
        ],
    }
    md = format_markdown(output)
    assert "## Deep extractions" in md
    assert "Key fact from page." in md


def test_scraper_uses_active_python_interpreter(monkeypatch):
    observed = {}

    def fake_run(args, **kwargs):
        observed["args"] = args
        observed["kwargs"] = kwargs
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(sys, "argv", ["supersearch", "acme", "--scrape=github_org"])
    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 0
    assert observed["args"] == [
        sys.executable,
        "-m",
        "supersearch.scrapers.github_org",
        "acme",
    ]
    assert observed["kwargs"] == {"capture_output": False, "check": False}


@pytest.mark.parametrize("args, words", [
    (["serach", "foo"], ["unknown command 'serach'", "Did you mean 'supersearch search'?"]),
    (["mpc"], ["Did you mean 'supersearch mcp'?", "supersearch search mpc"]),
    (["Verify", "a claim"], ["Did you mean 'supersearch verify'?"]),
    (["asyncio"], ["unknown command 'asyncio'", "supersearch search asyncio"]),
    (["python", "asyncio"], ["supersearch search 'python asyncio'"]),
    (["serach", "foo", "--source=hn"], ["Did you mean 'supersearch search'?"]),
    (["asyncio", "--sources", "hn"], ["unknown command 'asyncio'"]),
    (["--cache-claer"], ["unknown option '--cache-claer'"]),
    ([""], ["unknown command ''"]),
])
def test_mistyped_command_is_an_error_and_not_a_search(monkeypatch, capsys, args, words):
    def unexpected_search(*_args, **_kwargs):
        raise AssertionError("a mistyped command must not start a search")

    monkeypatch.setattr(cli.DuckDuckGoSearch, "search", unexpected_search)
    monkeypatch.setattr(sys, "argv", ["supersearch", *args])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    for word in words:
        assert word in captured.err


@pytest.mark.parametrize("args, option", [
    (["sqlite vector search", "--source"], "--source"),
    (["sqlite vector search", "--source", "--raw"], "--source"),
    (["sqlite vector search", "--source", ""], "--source"),
    (["sqlite vector search", "--source="], "--source"),
    (["asyncio", "--source"], "--source"),
    (["acme", "--scrape="], "--scrape"),
    (["acme inc", "--scrape"], "--scrape"),
])
def test_an_option_without_its_value_is_an_error_and_not_a_search(monkeypatch, capsys, args, option):
    def unexpected(*_args, **_kwargs):
        raise AssertionError("an incomplete option must not start anything")

    monkeypatch.setattr(cli.DuckDuckGoSearch, "search", unexpected)
    monkeypatch.setattr(subprocess, "run", unexpected)
    monkeypatch.setattr(sys, "argv", ["supersearch", *args])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == "" and f"{option} needs a value" in captured.err


@pytest.mark.parametrize("args", [
    ["sqlite vector search"],
    ["search engines"],
    ["sqlite vector search", "--unknown"],
    ["asyncio", "--no-cache"],
    ["asyncio", "--format=markdown", "-l"],
])
def test_legacy_queries_still_search(monkeypatch, args):
    queries = []
    monkeypatch.setattr(
        cli.DuckDuckGoSearch, "search", lambda self, query, **_kwargs: queries.append(query)
    )
    monkeypatch.setattr(sys, "argv", ["supersearch", *args])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1  # The stub finds nothing.
    assert queries == [args[0]]


# --- The old form's --source ----------------------------------------------------

REACHES = {
    "ddg": DuckDuckGoSearch,
    "hn": sources.HackerNewsSearch,
    "github": sources.GitHubSearch,
    "arxiv": sources.ArxivSearch,
    "semantic_scholar": sources.SemanticScholarSearch,
    "twitter": sources.TwitterSearch,
    "x": sources.TwitterSearch,
    "searxng": sources.SearXNGSearch,
    "marginalia": sources.MarginaliaSearch,
    "wiby": sources.WibySearch,
    "qwant": sources.QwantSearch,
    "ecosia": sources.EcosiaSearch,
    "startpage": sources.StartpageSearch,
    "lexology": sources_ext.LexologySource,
    "github_deep": sources_ext.GitHubDeepSource,
    "github-issues": sources.GitHubIssuesSearch,
}
FORMS = {"equals": lambda name: [f"--source={name}"], "space": lambda name: ["--source", name]}


def _run_old_form(monkeypatch, *args):
    """Run the old form with every source stubbed. Returns the exit code and what was reached."""
    reached = []
    unavailable = {
        sources_ext.EurLexSource, sources_ext.SSRNSource,
        sources_ext.OpenCorporatesSource, sources_ext.SECEdgarSource,
    }
    for cls in {*REACHES.values(), *unavailable}:
        def search(self, query, *_args, _cls=cls, **_kwargs):
            reached.append((_cls, getattr(self, "backend", None), query))
            return []

        monkeypatch.setattr(cls, "search", search, raising=False)
    monkeypatch.setattr(sys, "argv", ["supersearch", "gdpr fines", *args])
    with pytest.raises(SystemExit) as exc:
        main()
    return exc.value.code, reached


def test_every_source_is_covered_by_the_old_form_tests():
    assert set(REACHES) | set(product.unavailable_sources()) == set(product.available_sources())


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("name", sorted(product.unavailable_sources()))
@pytest.mark.parametrize("more", [[], ["--intelligence"], ["--expand"]], ids=str)
def test_the_old_form_refuses_an_unavailable_source(monkeypatch, capsys, name, form, more):
    code, reached = _run_old_form(monkeypatch, *FORMS[form](name), *more)
    captured = capsys.readouterr()
    assert (code, reached, captured.out) == (3, [], "")
    # The same reason and exit code as ``supersearch search --sources NAME``.
    assert f"{name} is unavailable: {product.unavailable_sources()[name]}" in captured.err


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("name", REACHES)
@pytest.mark.parametrize("more", [[], ["--intelligence"]], ids=str)
def test_the_old_form_reaches_the_source_it_names(monkeypatch, capsys, name, form, more):
    code, reached = _run_old_form(monkeypatch, *FORMS[form](name), *more)
    assert code == 1  # The stubs find nothing.
    assert [(cls, query) for cls, _, query in reached] == [(REACHES[name], "gdpr fines")]
    if name == "ddg":
        assert reached[0][1] == "duckduckgo"
    assert f"[{name}]" in capsys.readouterr().out


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("name", ["edgra", "HN", "hn,github", "google"])
@pytest.mark.parametrize("more", [[], ["--intelligence"]], ids=str)
def test_the_old_form_refuses_an_unknown_source(monkeypatch, capsys, name, form, more):
    code, reached = _run_old_form(monkeypatch, *FORMS[form](name), *more)
    captured = capsys.readouterr()
    assert (code, reached, captured.out) == (2, [], "")
    assert f"unknown source {name!r}" in captured.err and "semantic_scholar" in captured.err


def test_the_last_source_wins_in_the_old_form(monkeypatch):
    _, reached = _run_old_form(monkeypatch, "--source", "hn", "--source", "arxiv")
    assert [cls for cls, *_ in reached] == [sources.ArxivSearch]


@pytest.mark.parametrize("args", [[], ["--source=multi"]], ids=str)
def test_the_old_form_searches_the_web_without_a_named_source(monkeypatch, args):
    _, reached = _run_old_form(monkeypatch, *args)
    assert reached == [(DuckDuckGoSearch, "auto", "gdpr fines")]


def test_the_old_form_still_searches_all_sources(monkeypatch):
    asked = []
    monkeypatch.setattr(sources, "search_all", lambda query, **_kwargs: asked.append(query))
    code, reached = _run_old_form(monkeypatch, "--source=all")
    assert (code, reached, asked) == (1, [], ["gdpr fines"])
