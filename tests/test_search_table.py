"""``supersearch search --format table``: what a person reads, and what may not reach a terminal."""

from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
import sys
import unicodedata

import pytest

from supersearch import search_cli, sources
from supersearch.search import SearchResult
from supersearch.search_table import format_table

ROOT = Path(__file__).resolve().parents[1]
RECORDED = json.loads((ROOT / "product_evaluation/results/live-final/Q2.serial.json").read_text("utf-8"))
NASTY = [
    "\x1b[2J\x1b[31mred", "\x1b]0;title\x07", "\x1b]8;;https://evil.example\x1b\\link", "\x9b31m", "a\rb",
    "line\nhn            completed   99", "tab\tb", "\b\b\b", "\x00", "\x7f", "\u202eabc", "\u2066x\u2069",
    "zero\u200bwidth", "\u2028sep", "\ud800", "\ufeffbom", "\x85next", "\r\nwindows", "\U000e0041tag", "",
]


def _receipt(results=(), **legs):
    """A receipt whose sources are ``name=(status, count, diagnostics)``."""
    return {
        "query": "a question", "status": "partial", "result_count": len(results),
        "sources": [
            {"name": n, "status": s, "result_count": c, "diagnostics": d} for n, (s, c, d) in legs.items()
        ],
        "results": [
            {"rank": i, "title": t, "url": u, "snippet": "", "sources": ["hn"], "score": None}
            for i, (t, u) in enumerate(results, 1)
        ],
    }


def _fake(monkeypatch, **answers):
    """Replace every source. A string is a reported problem, a list holds the hits."""

    def make(answer):
        class Source:
            def search(self, query, max_results):
                if isinstance(answer, str):
                    sources.report(answer)
                    return []
                return answer[:max_results]
        return Source

    monkeypatch.setattr("supersearch.product._source_map", lambda: answers)
    monkeypatch.setattr(sources, "_source_map", lambda: {n: make(a) for n, a in answers.items()})
    return ["a question", "--sources", ",".join(answers)]


HIT = [SearchResult("A title", "https://a.example/", "")]


def test_the_table_in_the_readme_is_what_the_command_prints():
    printed = format_table(RECORDED).splitlines()
    block = (ROOT / "README.md").read_text("utf-8").split("```text\n")[1].split("\n```")[0].splitlines()
    assert block[:3] == printed[:3] and block[-4:] == ["", "...", *printed[-2:]]
    start, _, end = block[3].partition("...")  # The README leaves out the middle of the long reason.
    assert printed[3].startswith(start) and printed[3].endswith(end) and len(start) > 30 and len(end) > 30
    assert block[4:-4] == printed[4:4 + len(block) - 8] and len(block) == 11


def test_a_failed_source_shows_its_reason_and_the_sum_says_it_is_incomplete():
    lines = format_table(RECORDED).splitlines()
    assert lines[3].startswith("arxiv         failed      0   arXiv search error:")
    assert RECORDED["sources"][3]["diagnostics"][0] in lines[3]
    assert lines[-1] == "partial: 9 results. Incomplete, because of: arxiv."
    for result in RECORDED["results"]:
        assert f"{result['rank']}. [{result['sources'][0]}] {result['title']}" in lines
        assert f"   {result['url']}" in lines


@pytest.mark.parametrize(("answers", "code", "sentence"), [
    ({"hn": HIT}, 0, "ok: 1 result. Every source answered."),
    ({"hn": HIT, "arxiv": "down"}, 0, "partial: 1 result. Incomplete, because of: arxiv."),
    ({"hn": []}, 0, "no_results: no results. Every source answered, and none had a match for the text it was sent."),
    ({"hn": [], "arxiv": "down"}, 3,
     "unavailable: no results. This does not show that nothing exists. No full answer from: arxiv."),
])
def test_sentence_and_exit_code(monkeypatch, capsys, answers, code, sentence):
    args = _fake(monkeypatch, **answers)
    exits = []
    assert search_cli.main([*args, "--format", "table"], exit_process=exits.append) == code == exits[0]
    out, err = capsys.readouterr()
    assert sentence in out.splitlines() and err == ""
    assert ("arxiv         failed      0   down" in out.splitlines()) == ("arxiv" in answers)
    assert search_cli.main(args) == code  # The same code as for JSON.
    assert json.loads(capsys.readouterr().out)["status"] == sentence.partition(":")[0]


def test_json_stays_the_default_and_the_same(monkeypatch, capsys):
    monkeypatch.setattr(search_cli, "search", lambda *args, **options: RECORDED)
    search_cli.main(["q"])
    default = capsys.readouterr().out
    assert default == json.dumps(RECORDED, separators=(",", ":"), sort_keys=True) + "\n"
    search_cli.main(["q", "--format", "json"])
    assert capsys.readouterr().out == default
    search_cli.main(["q", "--pretty"])
    assert capsys.readouterr().out == json.dumps(RECORDED, indent=2, sort_keys=True) + "\n"


@pytest.mark.parametrize("text", NASTY, ids=ascii)
def test_no_text_from_the_web_can_steer_the_terminal(monkeypatch, capsys, text):
    hit = SearchResult(f"x{text}y", f"https://a.example/{''.join(text.split())}z", "")
    args = _fake(monkeypatch, hn=[hit], arxiv=f"refused {text}")
    assert search_cli.main([*args, "--format", "table"]) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert not [c for c in out if c != "\n" and unicodedata.category(c)[0] == "C"]
    assert len(out.split("\n")) == 8  # Two sources, the sum, title, link and the blank lines.


def test_a_link_with_control_characters_keeps_its_target():
    printed = format_table(_receipt([("t", "https://a.example/\x1b[2Jé\u202e")], hn=("completed", 1, [])))
    assert "\n   https://a.example/%1B[2Jé%E2%80%AE\n" in printed


def test_what_a_source_did_is_not_hidden():
    receipt = _receipt(ddg=("completed", 2, []), github=("completed", 0, []), hn=("degraded", 1, ["one", "two"]))
    receipt["sources"][0] |= {"from_cache": True, "cached_at": "2027-01-01T00:00:00Z", "query_sent": "a question"}
    receipt["sources"][1]["query_sent"] = "question"
    assert format_table(receipt).splitlines()[:4] == [
        "web (ddg)     completed   2   from the local cache, saved 2027-01-01T00:00:00Z",
        "github        completed   0   text sent: question",
        "hn            degraded    1   one",
        "                              two",
    ]


@pytest.mark.parametrize("path", ["", "u" * 5000])
@pytest.mark.parametrize("reason", ["down", "why " * 1500])
def test_the_last_screen_says_that_a_source_failed(monkeypatch, capsys, path, reason):
    url = f"https://a.example/{path}"
    args = _fake(monkeypatch, hn=[SearchResult("A title", url, "")], arxiv=reason)
    assert search_cli.main([*args, "--format", "table"]) == 0
    out = capsys.readouterr().out
    rows = [line[i:i + 80] for line in out.splitlines() for i in range(0, max(1, len(line)), 80)]
    assert rows[-24:][-1] == "partial: 1 result. Incomplete, because of: arxiv."
    assert rows[0].startswith("hn  ") and f"   {url}\n" in out
    search_cli.main(args)
    assert json.loads(capsys.readouterr().out)["results"][0]["url"] == url


def test_long_and_missing_titles():
    lines = format_table(_receipt([("t" * 5000, "https://a.example/" + "u" * 5000), (" ", "https://b.example/")],
                                  hn=("completed", 2, []))).splitlines()
    assert lines[2] == "1. [hn] " + "t" * 200 + "…"
    assert lines[3].endswith("u" * 5000)  # A link is never cut.
    assert lines[5] == "2. [hn] (no title)"


def test_a_terminal_without_utf8_gets_no_crash(monkeypatch):
    stream = TextIOWrapper(BytesIO(), encoding="ascii")
    args = _fake(monkeypatch, hn=[SearchResult("Zürich 東京", "https://a.example/", "")])
    monkeypatch.setattr(sys, "stdout", stream)
    assert search_cli.main([*args, "--format", "table"]) == 0
    assert b"Z\\xfcrich \\u6771\\u4eac" in stream.buffer.getvalue()


@pytest.mark.parametrize("extra", [["--pretty"], ["--list-sources"], ["--screen"], ["--screen-receipt", "-"]])
def test_options_that_do_not_fit_search_nothing(monkeypatch, capsys, extra):
    monkeypatch.setattr(search_cli, "search", lambda *args, **options: pytest.fail("searched"))
    query = [] if extra[0] == "--screen-receipt" else ["q"]
    with pytest.raises(SystemExit) as stopped:
        search_cli.main([*query, "--format", "table", *extra])
    assert stopped.value.code == 2
    assert "--format table cannot be combined with" in capsys.readouterr().err


def test_a_wrong_request_still_says_why(capsys):
    assert search_cli.main(["q", "--format", "table", "--sources", "nowhere"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("supersearch search: unknown source(s): nowhere")
