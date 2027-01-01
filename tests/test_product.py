"""Product V1 receipt and agent CLI controls."""

from __future__ import annotations

import json
import sys
from io import StringIO

import pytest

from supersearch import cache, product, search_cli
from supersearch import __main__ as root_cli
from supersearch.search import SearchResult


def _fake_search_all(
    query,
    *,
    sources,
    max_per_source,
    parallel,
    overall_timeout,
    jitter_max,
    rerank,
    diagnostics,
    source_statuses,
):
    assert query == "useful query"
    assert sources == ["ddg", "github"]
    assert max_per_source == 2
    assert overall_timeout == 4.5
    assert jitter_max == 0.0
    assert rerank is False
    source_statuses.extend(
        [
            {
                "name": "ddg",
                "status": "completed",
                "result_count": 1,
                "diagnostics": [],
            },
            {
                "name": "github",
                "status": "failed",
                "result_count": 0,
                "diagnostics": ["rate limited"],
            },
        ]
    )
    return [
        SearchResult(
            "Useful page",
            "https://example.test/useful",
            "Useful snippet",
            sources=["ddg"],
        )
    ]


def test_product_receipt_is_versioned_partial_and_model_free(monkeypatch):
    monkeypatch.setattr(product, "_source_map", lambda: {"ddg": object, "github": object})
    monkeypatch.setattr(product, "search_all", _fake_search_all)

    receipt = product.search(
        " useful query ",
        sources=["ddg", "github"],
        max_per_source=2,
        deadline_seconds=4.5,
    )

    assert receipt["schema_version"] == "supersearch.search.v1"
    assert receipt["status"] == "partial"
    assert receipt["execution"]["mode"] == "parallel"
    assert receipt["execution"]["deadline_enforced"] is True
    assert receipt["execution"]["llm_required"] is False
    assert receipt["sources"][1]["status"] == "failed"
    assert receipt["results"][0]["sources"] == ["ddg"]
    assert receipt["results"][0]["url"] == "https://example.test/useful"


def test_product_ddgs_discards_relative_redirects_and_reports_degraded_coverage(
    monkeypatch, tmp_cache_dir
):
    from types import SimpleNamespace

    monkeypatch.setattr(cache, "DEFAULT_CACHE_DIR", tmp_cache_dir)
    query = "test software listings"
    assert cache.put(
        "ddgs:auto:limit=3:whole",
        query,
        [{"title": "Relative", "url": "/go/v1/opaque", "snippet": ""}],
    )
    provider_results = iter(
        [
            [
                {"title": "Primary", "href": "https://example.test/project"},
                {"title": "Redirect", "href": "/go/v1/opaque"},
                {"title": "Other", "href": "mailto:someone@example.test"},
            ],
            [{"title": "Redirect", "href": "/go/v1/another"}],
        ]
    )
    monkeypatch.setattr(
        "supersearch.search.DDGS",
        lambda **options: SimpleNamespace(text=lambda *args, **kwargs: next(provider_results)),
    )

    receipt = product.search(query, sources=["ddg"])
    assert receipt["status"] == "partial"
    assert receipt["sources"][0]["status"] == "degraded"
    assert receipt["sources"][0]["result_count"] == 1
    assert [result["url"] for result in receipt["results"]] == ["https://example.test/project"]
    assert receipt["sources"][0]["diagnostics"] == [
        "DDGS skipped 2 result(s) without an absolute HTTP(S) URL"
    ]

    # The partly usable response must not be cached as clean coverage.
    receipt = product.search(query, sources=["ddg"])
    assert receipt["status"] == "unavailable"
    assert receipt["sources"][0]["status"] == "failed"
    assert receipt["results"] == []


@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize(
    ("urls", "status", "source_status", "usable"),
    [
        ([], "no_results", "completed", 0),
        (["", "/opaque", "mailto:opaque@example.test", {"opaque": 1}], "unavailable", "failed", 0),
        ([{"opaque": 1}, "https://example.test/a", "/opaque"], "partial", "degraded", 1),
        (["https://example.test/a"] * 2, "ok", "completed", 2),
    ],
)
def test_product_counts_usable_provider_urls_before_deduplication(
    monkeypatch, parallel, urls, status, source_status, usable
):
    from unittest.mock import Mock

    response = Mock()
    response.json.return_value = {"results": [{"title": "A", "url": url} for url in urls]}
    monkeypatch.setattr("supersearch.sources.requests.get", Mock(return_value=response))

    receipt = product.search("example", sources=["searxng"], max_per_source=4, parallel=parallel)
    source = receipt["sources"][0]
    assert receipt["status"] == status
    assert source["status"] == source_status
    assert source["result_count"] == usable
    assert bool(source["diagnostics"]) == (usable < len(urls))
    assert "opaque" not in json.dumps(receipt)
    expected = ["https://example.test/a"] if usable else []
    assert receipt["result_count"] == len(expected)
    assert [result["url"] for result in receipt["results"]] == expected
    assert all(result["sources"] == ["searxng"] for result in receipt["results"])


def test_product_receipt_validates_against_published_schema(monkeypatch):
    from pathlib import Path

    from jsonschema import Draft202012Validator, FormatChecker

    monkeypatch.setattr(product, "_source_map", lambda: {"ddg": object, "github": object})
    monkeypatch.setattr(product, "search_all", _fake_search_all)
    receipt = product.search(
        "useful query",
        sources=["ddg", "github"],
        max_per_source=2,
        deadline_seconds=4.5,
    )
    schema_path = Path(__file__).parents[1] / "docs" / "search-receipt-v1.schema.json"
    schema = json.loads(schema_path.read_text())
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(receipt)


def test_nonfinite_optional_score_is_normalized_to_json_null():
    result = SearchResult("t", "https://example.test", "s", score=float("nan"))
    assert product._result_dict(result, 1)["score"] is None


def test_result_dict_normalizes_nullable_third_party_text():
    result = SearchResult(None, "https://example.test", None, sources=["ddg"])
    normalized = product._result_dict(result, 1)
    assert normalized["title"] == ""
    assert normalized["snippet"] == ""
    assert normalized["url"] == "https://example.test"
    assert normalized["sources"] == ["ddg"]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"query": ""}, "non-empty"),
        ({"query": "q", "sources": []}, "at least one"),
        ({"query": "q", "sources": ["ddg", "ddg"]}, "duplicates"),
        ({"query": "q", "sources": ["unknown"]}, "unknown source"),
        ({"query": "q", "max_per_source": 0}, "at least 1"),
        ({"query": "q", "max_per_source": 1.5}, "at least 1"),
        ({"query": "q", "deadline_seconds": 0}, "greater than 0"),
        ({"query": "q", "deadline_seconds": float("nan")}, "finite number"),
        ({"query": "q", "deadline_seconds": float("inf")}, "finite number"),
        ({"query": "q", "deadline_seconds": float("-inf")}, "finite number"),
        ({"query": "q", "deadline_seconds": 3601}, "no more than 3600"),
        ({"query": "q", "rerank": True}, "not supported"),
    ],
)
def test_product_rejects_ambiguous_inputs(monkeypatch, kwargs, message):
    monkeypatch.setattr(
        product,
        "_source_map",
        lambda: {name: object for name in product.DEFAULT_SOURCES},
    )
    with pytest.raises(ValueError, match=message):
        product.search(**kwargs)


@pytest.mark.parametrize(
    ("deadline", "message"),
    [
        (10**400, "no more than 3600"),
        (-(10**400), "greater than 0"),
        (2**1024, "no more than 3600"),
        (2**1024 - 2**970, "no more than 3600"),  # smallest int float() rejects
    ],
    ids=["huge", "negative-huge", "2**1024", "first-overflow"],
)
def test_product_rejects_int_deadline_beyond_float_range(monkeypatch, deadline, message):
    calls = []
    monkeypatch.setattr(
        product, "search_all", lambda *args, **kwargs: calls.append((args, kwargs))
    )
    with pytest.raises(ValueError, match=message):
        product.search("q", sources=["ddg"], deadline_seconds=deadline)
    assert calls == []


def test_product_accepts_documented_maximum_deadline(monkeypatch):
    calls = []

    def recording_search_all(query, **kwargs):
        calls.append((query, kwargs))
        return []

    monkeypatch.setattr(product, "search_all", recording_search_all)
    receipt = product.search("q", sources=["ddg"], deadline_seconds=3600)
    assert len(calls) == 1
    assert calls[0][1]["overall_timeout"] == 3600
    assert receipt["execution"]["deadline_seconds"] == 3600


def test_cli_stdout_is_exactly_one_json_document(monkeypatch, capsys):
    receipt = {
        "schema_version": "supersearch.search.v1",
        "query": "q",
        "status": "ok",
        "sources": [],
        "results": [],
    }
    monkeypatch.setattr(search_cli, "search", lambda *args, **kwargs: receipt)

    assert search_cli.main(["q", "--pretty"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == receipt
    assert captured.out.count("{\n") == 1


def test_cli_routes_source_stdout_noise_to_stderr(monkeypatch, capsys):
    receipt = {
        "schema_version": "supersearch.search.v1",
        "query": "q",
        "status": "ok",
        "sources": [],
        "results": [],
    }

    def noisy_search(*args, **kwargs):
        print("ADAPTER STDOUT")
        return receipt

    monkeypatch.setattr(search_cli, "search", noisy_search)

    assert search_cli.main(["q"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == receipt
    assert "ADAPTER STDOUT" not in captured.out
    assert "ADAPTER STDOUT" in captured.err


def test_cli_unavailable_receipt_has_distinct_exit(monkeypatch, capsys):
    receipt = {"status": "unavailable"}
    monkeypatch.setattr(search_cli, "search", lambda *args, **kwargs: receipt)

    assert search_cli.main(["q"]) == 3
    assert json.loads(capsys.readouterr().out) == receipt


def test_cli_rejects_nonfinite_deadline_without_emitting_invalid_json(capsys):
    assert search_cli.main(["q", "--deadline", "nan"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "finite number" in captured.err


def test_list_sources_is_machine_readable(monkeypatch, capsys):
    monkeypatch.setattr(product, "_source_map", lambda: {"ddg": object, "github": object})
    assert search_cli.main(["--list-sources"]) == 0
    assert json.loads(capsys.readouterr().out) == {"sources": ["ddg", "github"], "unavailable": {}}


def test_root_search_flushes_then_uses_hard_process_exit(monkeypatch, capsys):
    class HardExit(Exception):
        def __init__(self, code):
            self.code = code

    monkeypatch.setattr(sys, "argv", ["supersearch", "search", "q"])
    monkeypatch.setattr(
        search_cli, "search", lambda *args, **kwargs: {"status": "unavailable"}
    )
    def exit_process(code):
        assert sys.stdout is sys.stderr
        assert json.loads(capsys.readouterr().out)["status"] == "unavailable"
        raise HardExit(code)

    monkeypatch.setattr(root_cli.os, "_exit", exit_process)

    with pytest.raises(HardExit) as raised:
        root_cli.main()
    assert raised.value.code == 3


def test_receipt_coverage_projects_only_allowed_fields(monkeypatch, capsys, tmp_path):
    receipt = {
        "schema_version": product.SCHEMA_VERSION,
        "status": "partial",
        "query": "private search query",
        "retrieved_at": "2026-12-04T12:00:00Z",
        "result_count": 1,
        "results": [{
            "title": "private title",
            "url": "https://example.invalid/private",
            "snippet": "private snippet",
            "sources": ["hn", "github"],
        }],
        "sources": [
            {"name": "hn", "status": "completed", "result_count": 1},
            {"name": "github", "status": "degraded", "result_count": 1,
             "diagnostics": ["private diagnostic"]},
        ],
    }
    expected = {
        "schema_version": "supersearch.coverage.v1",
        "status": "partial",
        "result_count": 1,
        "sources": [
            {"name": "hn", "status": "completed", "result_count": 1},
            {"name": "github", "status": "degraded", "result_count": 1},
        ],
    }
    path = tmp_path / "saved receipt.json"
    path.write_text(json.dumps(receipt), encoding="utf-8")

    for argument in (str(path), "-"):
        monkeypatch.setattr(sys, "argv", ["supersearch", "receipt-coverage", argument])
        monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(receipt)))
        with pytest.raises(SystemExit) as raised:
            root_cli.main()
        assert raised.value.code == 0
        output = capsys.readouterr()
        assert json.loads(output.out) == expected
        assert output.err == ""


def test_receipt_coverage_missing_file_exits_with_usage(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["supersearch", "receipt-coverage"])

    with pytest.raises(SystemExit) as raised:
        root_cli.main()

    assert raised.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "usage: supersearch receipt-coverage" in output.err


@pytest.mark.parametrize(
    ("status", "source_status", "count"),
    [("ok", "completed", 1), ("no_results", "completed", 0),
     ("unavailable", "timed_out", 0), ("unavailable", "failed", 0)],
)
def test_receipt_coverage_preserves_status(status, source_status, count):
    from supersearch.receipt_coverage import project_coverage

    assert project_coverage({
        "schema_version": product.SCHEMA_VERSION,
        "status": status,
        "result_count": count,
        "results": [{}] * count,
        "sources": [{"name": "hn", "status": source_status, "result_count": count}],
    })["status"] == status


@pytest.mark.parametrize(
    "override",
    [
        {"schema_version": "private schema"},
        {"result_count": True},
        {"results": [{}]},
        {"status": "ok"},
        {"sources": [{"name": "private source", "status": "completed", "result_count": 0}]},
        {"sources": [{"name": "hn", "status": "private state", "result_count": 0}]},
        {"sources": [{"name": "hn", "status": "completed", "result_count": False}]},
        {"sources": [{"name": "hn", "status": "completed", "result_count": 0}] * 2},
    ],
)
def test_receipt_coverage_rejects_invalid_input_without_echo(override, monkeypatch, capsys):
    from supersearch.receipt_coverage import main

    receipt = {
        "schema_version": product.SCHEMA_VERSION,
        "status": "no_results",
        "result_count": 0,
        "results": [],
        "sources": [{"name": "hn", "status": "completed", "result_count": 0}],
        **override,
    }
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(receipt)))
    assert main(["-"]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.startswith("Unable to project coverage from the supplied search receipt. The input is not a")
    assert "private" not in output.err and output.err.count("\n") == 1

@pytest.mark.parametrize(
    ("state", "count", "attributions"),
    [
        ("failed", 1, []),
        ("timed_out", 1, []),
        ("degraded", 0, []),
        ("completed", 0, [["hn"]]),
        ("completed", 1, [["hn"], ["hn"]]),
        ("completed", 1, [["private source"]]),
        ("completed", 1, [["github"]]),  # registered, but absent from the receipt
        ("completed", 1, [["hn", "hn"]]),
        ("completed", 1, [[["private source"]]]),
        ("completed", 1, [[]]),
        ("completed", 1, [None]),
        ("completed", 1, ["hn"]),
    ],
)
@pytest.mark.parametrize("batch", [False, True])
def test_coverage_rejects_contradictions_without_echo(
    state, count, attributions, batch, monkeypatch, capsys
):
    from supersearch.receipt_coverage import main

    results = [
        {"url": f"https://private.invalid/{i}", "sources": names}
        for i, names in enumerate(attributions)
    ]
    status = product._receipt_status(len(results), state != "completed")
    receipt = {
        "schema_version": product.SCHEMA_VERSION,
        "query": "private query",
        "status": status,
        "result_count": len(results),
        "results": results,
        "sources": [{"name": "hn", "status": state, "result_count": count}],
    }
    if batch:
        receipt = {
            "schema_version": "supersearch.batch.v1",
            "status": status,
            "queries": [{"id": 1, "query": "private query", "status": status, "receipt": receipt}],
            "result_count": len(results),
            "results": results,
        }
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(receipt)))
    assert main(["--batch", "-"] if batch else ["-"]) == 2
    output = capsys.readouterr()
    assert not output.out
    assert output.err.startswith("Unable to project coverage from the supplied search receipt. The input is not a")
    assert "private" not in output.err and output.err.count("\n") == 1


def test_coverage_accounts_for_each_attribution_before_deduplication():
    from supersearch.receipt_coverage import project_coverage

    receipt = {
        "schema_version": product.SCHEMA_VERSION,
        "status": "ok",
        "result_count": 2,
        "results": [{"sources": ["hn", "github"]}, {"sources": ["github"]}],
        "sources": [
            {"name": "hn", "status": "completed", "result_count": 2},
            {"name": "github", "status": "completed", "result_count": 2},
        ],
    }
    assert project_coverage(receipt)["sources"] == receipt["sources"]
    # Aggregate hits still outnumber URLs, but GitHub could not supply both.
    receipt["sources"][1]["result_count"] = 1
    with pytest.raises(ValueError):
        project_coverage(receipt)

    # A placeholder with no provenance still needs one unclaimed hit.
    receipt["results"][1] = {}
    assert project_coverage(receipt)["result_count"] == 2
    receipt["sources"][0]["result_count"] = 1
    with pytest.raises(ValueError):
        project_coverage(receipt)
