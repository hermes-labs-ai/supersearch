"""The ``github-issues`` source: what is sent, what is shown, and GitHub's limit."""

import json
import time
from unittest.mock import Mock

import pytest

from supersearch import fanout_search, product, search_cli, sources

ISSUE = {"title": "It breaks", "state": "closed", "comments": 4, "body": "Pin it to 1.2",
         "html_url": "https://github.com/a/b/issues/1"}


def _github(monkeypatch, status=200, headers=None, body=None):
    asked = []

    def get(url, **options):
        asked.append((url, options))
        answer = {"total_count": 1, "items": [ISSUE]} if body is None else body
        return Mock(status_code=status, headers=headers or {}, json=lambda: answer)

    monkeypatch.setattr("requests.get", get)
    return asked


def _leg(text="Error: it breaks"):
    receipt = fanout_search(text, sources=["github-issues"])
    return receipt, receipt["sources"][0]


def test_it_runs_only_when_named(monkeypatch):
    assert "github-issues" in product.available_sources()
    assert "github-issues" not in product.DEFAULT_SOURCES
    monkeypatch.setattr(sources.GitHubIssuesSearch, "search", lambda *a, **k: pytest.fail("asked"))
    for name in ("DuckDuckGoSearch",):
        monkeypatch.setattr(f"supersearch.search.{name}.search", lambda *a, **k: [])
    for name in ("HackerNewsSearch", "GitHubSearch", "ArxivSearch", "TwitterSearch"):
        monkeypatch.setattr(sources, name, lambda: Mock(search=lambda *a, **k: [], accepts_deadline=False))
    fanout_search("q")
    sources.search_all("q")


@pytest.mark.parametrize(("text", "sent"), [
    ("TypeError: x is not a function", "TypeError x is not a function"),
    ("NOT NULL constraint failed: users.id", "not NULL constraint failed users.id"),
    ("error: unknown option --save-dev AND more", "error unknown option save-dev and more"),
    ("repo:a/b is:pr author:me", "repo a/b is pr author me"),
    ("'DataFrame' object has no attribute 'append'", "'DataFrame' object has no attribute 'append'"),
    ('say "hi" (now) > 3 & < 4', "say hi now 3 4"),
    ("line one\r\n\tline two\r\n", "line one line two"),
    ("Ошибка: файл не найден", "Ошибка файл не найден"),
    ("错误：找不到模块", "错误 找不到模块"),
    ("/srv/customer/app/key=abc123", "/srv/customer/app/key abc123"),  # Nothing private is taken out.
    ("\x1b[31mred\x1b[0m", "31mred 0m"),
])
def test_what_is_sent(monkeypatch, text, sent):
    asked = _github(monkeypatch)
    _, leg = _leg(text)
    assert asked[0][1]["params"]["q"] == leg["query_sent"] == sent + " is:issue"


@pytest.mark.parametrize("text", ["word " * 500, "x" * 5000])
def test_a_long_text_is_cut_and_the_table_shows_what_was_sent(monkeypatch, capsys, text):
    asked = _github(monkeypatch)
    assert search_cli.main([text, "--sources", "github-issues", "--format", "table"]) == 0
    sent = asked[0][1]["params"]["q"]
    assert 190 < len(sent.removesuffix(" is:issue")) <= 200
    assert f"github-issues  completed   1   text sent: {sent}\n" in capsys.readouterr().out


@pytest.mark.parametrize("text", ["???", "-- // ''", "..."])
def test_a_text_without_words_sends_nothing(monkeypatch, text):
    asked = _github(monkeypatch)
    receipt, leg = _leg(text)
    assert asked == [] and leg["query_sent"] is None
    assert (receipt["status"], leg["status"]) == ("unavailable", "failed")
    assert leg["diagnostics"] == ["GitHub issue search needs at least one word. Nothing was sent."]


@pytest.mark.parametrize(("fields", "title"), [
    ({}, "[closed] It breaks"),
    ({"state_reason": "completed"}, "[closed] It breaks"),
    ({"state_reason": "not_planned"}, "[closed, not planned] It breaks"),
    ({"state": "open"}, "[open] It breaks"),
    ({"state": None, "title": None, "body": None}, "[state unknown] "),
])
def test_open_or_closed_is_shown(monkeypatch, fields, title):
    _github(monkeypatch, body={"total_count": 1, "items": [ISSUE | fields]})
    receipt, _ = _leg()
    assert receipt["results"][0]["title"] == title
    assert receipt["results"][0]["snippet"].startswith("4 comments | ")


OTHER = {"number": 4312, "title": "Need to create a table first", "body": "Is this on purpose?"}


@pytest.mark.parametrize(("text", "issues", "warned"), [
    ("socket failed on port 4312", [OTHER], True),
    ("socket failed on port 4312.", [OTHER, OTHER | {"title": None, "body": None}], True),
    ("socket failed at app.py:12", [OTHER | {"number": 12}], True),
    ("socket failed on port 4312", [OTHER | {"number": 7}], False),
    ("socket failed on port 4312", [OTHER, OTHER | {"number": 7}], False),  # One may be a real match.
    ("HTTP 404 Not Found", [{"number": 404, "title": "HTTP 404 Not Found", "body": "HTTP 404 Not Found"}], False),
    ("Cannot load sqlite3 extension", [{"number": 3, "title": "Cannot load sqlite3 extension"}], False),
    ("Cannot load sqlite3 extension", [OTHER | {"number": 3}], False),  # The 3 is no word of its own.
    ("socket failed on port 4312", [OTHER | {"body": "x " * 300 + "SOCKET FAILED on port 80"}], False),
    ("socket failed on port 4312", [OTHER | {"body": "The socket is on"}], False),  # Half of the words.
    ("socket failed on port 4312", [OTHER | {"body": "Websockets support"}], True),  # Parts of words do not count.
    ("错误 找不到模块 4312", [OTHER | {"body": "启动时找不到模块。"}], False),
])
def test_matches_of_a_mere_number_are_not_ok(monkeypatch, capsys, text, issues, warned):
    _github(monkeypatch, body={"total_count": 9, "items": [ISSUE | issue for issue in issues]})
    receipt, leg = _leg(text)
    warning = (
        "All returned issue numbers occur in your search text. GitHub may have matched those "
        "numbers alone. Try again without line numbers or ports."
    )
    assert (receipt["status"], leg["status"]) == (("partial", "degraded") if warned else ("ok", "completed"))
    assert leg["diagnostics"] == ([warning] if warned else []) and leg["result_count"] == len(issues)
    search_cli.main([text, "--sources", "github-issues", "--format", "table"])
    out = capsys.readouterr().out
    assert (warning in out.splitlines()[0]) == warned
    assert out.splitlines()[-1].startswith("partial: " if warned else "ok: ")


def test_no_login_is_ever_sent(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "stub-token")
    ((_, options),) = (_github(monkeypatch), _leg())[0]
    assert "stub-token" not in json.dumps(options["headers"]) and "Authorization" not in options["headers"]
    assert options["auth"] is sources.no_login and options["allow_redirects"] is False


LIMIT = ("GitHub refused the issue search: HTTP {}. Too many searches. Without a login GitHub allows "
         "about 10 a minute for everyone at your internet address.")


@pytest.mark.parametrize(("status", "headers", "more"), [
    (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1798819030"},
     " Try again after 2027-01-01 15:57:10 UTC, in 30 seconds."),
    (403, {"Retry-After": "60"}, " Try again after 2027-01-01 15:57:40 UTC, in 60 seconds."),
    (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1"},
     " You can try again now."),
    (429, {}, ""),
    (429, {"Retry-After": "soon\x1b"}, ""),
    (429, {"Retry-After": "9" * 50}, ""),
])
def test_the_limit_is_a_failed_source_with_the_reason(monkeypatch, capsys, status, headers, more):
    monkeypatch.setattr(time, "time", lambda: 1798819000.0)
    _github(monkeypatch, status, headers, {})
    receipt, leg = _leg()
    assert (receipt["status"], leg["status"]) == ("unavailable", "failed")
    assert leg["diagnostics"] == [LIMIT.format(status) + more]
    assert search_cli.main(["it breaks", "--sources", "github-issues", "--format", "table"]) == 3
    assert f"failed      0   {leg['diagnostics'][0]}\n" in capsys.readouterr().out


@pytest.mark.parametrize(("status", "body", "reason"), [
    (403, {"message": "You have exceeded a secondary\x1b rate limit"},
     'HTTP 403. It said: "You have exceeded a secondary rate limit" (untrusted text from the service)'),
    (422, {"message": "Validation Failed"}, 'HTTP 422. It said: "Validation Failed" (untrusted'),
    (500, [], "HTTP 500."),
    (301, {}, "HTTP 301."),
])
def test_any_other_refusal_is_failed_too(monkeypatch, status, body, reason):
    _github(monkeypatch, status, body=body)
    receipt, leg = _leg()
    assert (receipt["status"], leg["status"]) == ("unavailable", "failed")
    assert reason in leg["diagnostics"][0]


def test_the_help_says_what_it_is_for(capsys):
    with pytest.raises(SystemExit):
        search_cli.main(["--help"])
    said = " ".join(capsys.readouterr().out.split())
    assert "error message, not a general question" in said
    assert "Your text goes to GitHub, so remove paths, names and keys first" in said
