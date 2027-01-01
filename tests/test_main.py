"""Tests for the CLI entry point and formatters in supersearch.__main__."""

import shlex
import subprocess
import sys
from unittest.mock import Mock

import pytest

import supersearch.__main__ as cli
from supersearch.__main__ import format_markdown, format_result, main
from supersearch import __version__, product, search_cli, sources, sources_ext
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


def _searched(monkeypatch, *args):
    """Run the old form without a network. Returns the exit code and the queries that were searched."""
    queries = []
    monkeypatch.setattr(
        cli.DuckDuckGoSearch, "search", lambda self, query, **_kwargs: queries.append(query)
    )
    monkeypatch.setattr(sys, "argv", ["supersearch", *args])
    with pytest.raises(SystemExit) as exc:
        main()
    return exc.value.code, queries


@pytest.mark.parametrize(("args", "named", "command"), [
    (["--sources=github"], "'--sources'", "search 'agent memory' --sources=github"),
    (["--sources", "hn,web"], "'--sources'", "search 'agent memory' --sources=hn,web"),
    (["--limit=3"], "'--limit'", "search 'agent memory' --max-per-source=3"),
    (["--limit", "3", "python"], "'--limit'", "search 'agent memory python' --max-per-source=3"),
    (["-n", "5"], "'-n'", "search 'agent memory' --max-per-source=5"),
    (["--source=hn", "--max-results=3"], "'--max-results'",
     "search 'agent memory' --sources=hn --max-per-source=3"),
    (["--format=table"], "'--format=table'", "search 'agent memory' --format=table"),
    (["--format=Table"], "'--format=Table'", "search 'agent memory' --format=table"),
    (["--format", "table"], "'--format'", "search 'agent memory' --format=table"),
    (["--format=json", "--pretty"], "'--pretty'", "search 'agent memory' --format=json --pretty"),
    (["--sources=hn", "--", "--literal"], "'--sources'", "search 'agent memory --literal' --sources=hn"),
    # No command, because something would be lost.
    (["-v"], "'-v'", None),
    (["--help"], "'--help'", None),
    (["--sourcs=github"], "'--sourcs'", None),
    (["--format=table", "--list-sources"], "'--format=table', '--list-sources'", None),
    (["--source=github", "--bogus"], "'--bogus'", None),
    (["--sources=hn", "--verbose"], "'--sources', '--verbose'", None),
    (["--sources=hn", "--limit=0"], "'--sources', '--limit'", None),
    (["--sources=nonsense"], "'--sources'", None),
    (["--limit=many"], "'--limit'", None),
    (["--limit"], "'--limit'", None),
    (["-n5"], "'-n5'", None),
    (["--engine=hn"], "'--engine'", None),
    (["--engine", "hn"], "'--engine'", None),
    (["--limit", "-3"], "'--limit'", None),
    (["--pretty", "--raw"], "'--pretty'", None),
    (["--out=x", "--bogus"], "'--bogus'", None),
    (["--source=all", "--bogus"], "'--bogus'", None),
    (["--source=hn", "--sources=github"], "'--sources'", None),
    (["--format=markdown", "--bogus"], "'--bogus'", None),
    (["--format=table", "--pretty"], "'--format=table', '--pretty'", None),
])
def test_the_old_form_refuses_an_unknown_option(monkeypatch, capsys, args, named, command):
    code, queries = _searched(monkeypatch, "agent memory", *args)
    captured = capsys.readouterr()
    assert (code, queries, captured.out) == (2, [], "")
    assert f"unknown option {named} after" in captured.err
    expected = f"Run: supersearch {command}" if command else "See 'supersearch search --help'."
    assert captured.err.splitlines()[1:] == [expected]


def test_the_command_to_run_instead_keeps_a_query_that_begins_with_a_dash(monkeypatch, capsys):
    code, queries = _searched(monkeypatch, "--save-dev error", "--sources=hn")
    assert (code, queries) == (2, [])
    line = capsys.readouterr().err.splitlines()[-1]
    assert line == "Run: supersearch search --sources=hn -- '--save-dev error'"
    args = search_cli.build_parser().parse_args(shlex.split(line)[3:])
    assert (args.query, args.sources) == ("--save-dev error", "hn")


@pytest.mark.parametrize("out", [["--out", "results folder"], ["--out=results folder"]], ids=["space", "equals"])
@pytest.mark.parametrize("option", [["--format=table"], ["--sources=hn"]], ids=str)
@pytest.mark.parametrize("literal", [[], ["--", "--literal"]], ids=["", "literal"])
def test_no_command_is_shown_without_the_folder(monkeypatch, capsys, out, option, literal):
    for args in ([*out, *option], [*option, *out]):
        assert _searched(monkeypatch, "two words", *args, *literal) == (2, [])
        err = capsys.readouterr().err
        assert err.splitlines()[1:] == ["See 'supersearch search --help'."]


@pytest.mark.parametrize("option", ["--keep-days", "--keep-days=3", "-k"])
@pytest.mark.parametrize("documented", [True, False])
def test_an_option_added_later_is_not_left_out_of_the_command(monkeypatch, capsys, option, documented):
    if documented:  # As if a later version knew it in the form without a command.
        monkeypatch.setattr(cli, "LEGACY_FLAGS", {*cli.LEGACY_FLAGS, option})
    assert _searched(monkeypatch, "two words", option, "--sources=hn") == (2, [])
    assert capsys.readouterr().err.splitlines()[1:] == ["See 'supersearch search --help'."]


@pytest.mark.parametrize(("args", "last"), [
    (["asyncio", "--sources", "hn"], "To search for it, run: supersearch search asyncio --sources=hn"),
    (["asyncio", "--", "--foo"], "To search for it, run: supersearch search 'asyncio --foo'"),
    (["asyncio", "--engine=hn"], "See 'supersearch search --help'."),
])
def test_the_command_for_a_single_word_keeps_everything_too(monkeypatch, capsys, args, last):
    assert _searched(monkeypatch, *args) == (2, [])
    assert capsys.readouterr().err.splitlines()[-1] == last


@pytest.mark.parametrize(("args", "query"), [
    (["agent memory", "python"], "agent memory python"),
    (["agent memory", "--no-cache", "python", "3"], "agent memory python 3"),
    (["agent memory", "--source", "ddg", "python"], "agent memory python"),
    (["agent memory", "--", "--sources=hn", "--cache-clear"], "agent memory --sources=hn --cache-clear"),
    (["agent memory", "--", "--scrape=github_org"], "agent memory --scrape=github_org"),
    (["agent memory", "-", "python"], "agent memory - python"),
    (["agent memory", "-5", "-0.5"], "agent memory -5 -0.5"),
    (["agent memory", "--", "-n", "5"], "agent memory -n 5"),
    (["--", "--save-dev"], "--save-dev"),
    (["--", "--save-dev", "error"], "--save-dev error"),
    (["--save-dev error"], "--save-dev error"),
])
def test_words_after_the_query_and_after_two_dashes_are_searched(monkeypatch, args, query):
    assert _searched(monkeypatch, *args) == (1, [query])  # The stub finds nothing.


@pytest.mark.parametrize("args", [["--"], ["--", " "], ["asyncio", "--", "--foo"]], ids=str)
def test_two_dashes_do_not_make_a_command_out_of_nothing(monkeypatch, args):
    assert _searched(monkeypatch, *args) == (2, [])


def test_a_scraper_still_gets_its_own_options(monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda args, **_kw: seen.append(args) or Mock(returncode=0))
    assert _searched(monkeypatch, "acme", "--scrape=github_org", "--limit=3", "--", "x") == (0, [])
    assert seen[0][3:] == ["acme", "--limit=3", "--", "x"]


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


def test_web_is_ddg_in_the_old_form(monkeypatch, capsys):
    code, reached = _run_old_form(monkeypatch, "--source=web")
    assert (code, reached) == (1, [(DuckDuckGoSearch, "duckduckgo", "gdpr fines")])
    assert "[ddg]" in capsys.readouterr().out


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
