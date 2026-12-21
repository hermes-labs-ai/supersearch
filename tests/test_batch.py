"""Behavior of bounded multi-query search through both entry points."""

import json
from pathlib import Path
import sys
from threading import Event
import time

from jsonschema import Draft202012Validator
import pytest
from referencing import Registry, Resource

from supersearch import __main__ as root_cli, batch, batch_search
from supersearch.search import SearchResult
from supersearch.receipt_coverage import project_batch_coverage


def test_batch_preserves_each_receipt_and_fuses_by_exact_url(monkeypatch):
    def search_source(query, *, sources, max_per_source, source_statuses, **kwargs):
        urls = {
            "tool syntax": ["syntax", "shared"],
            "adoption examples": ["example", "shared"],
        }
        source_statuses.append(
            {"name": "ddg", "status": "completed", "result_count": 2, "diagnostics": []}
        )
        return [
            SearchResult(url, f"https://example.test/{url}", "hit", sources=["ddg"])
            for url in urls[query]
        ]

    monkeypatch.setattr("supersearch.product.search_all", search_source)
    receipt = batch_search([" tool syntax ", "adoption examples"], sources=["ddg"])
    assert receipt["status"] == "ok"
    assert [row["query"] for row in receipt["queries"]] == ["tool syntax", "adoption examples"]
    assert all(row["receipt"]["execution"]["llm_required"] is False for row in receipt["queries"])
    assert [r["title"] for r in receipt["results"]] == ["shared", "syntax", "example"]
    assert receipt["results"][0]["observations"] == [
        {"query_id": 1, "rank": 2, "sources": ["ddg"]},
        {"query_id": 2, "rank": 2, "sources": ["ddg"]},
    ]
    assert project_batch_coverage(receipt)["result_count"] == 3
    docs = Path(__file__).resolve().parents[1] / "docs"
    source_schema = json.loads((docs / "search-receipt-v1.schema.json").read_text())
    batch_schema = json.loads((docs / "batch-receipt-v1.schema.json").read_text())
    registry = Registry().with_resource(
        source_schema["$id"], Resource.from_contents(source_schema)
    )
    Draft202012Validator(batch_schema, registry=registry).validate(receipt)


def test_shared_deadline_retains_completed_work_and_marks_unsent_queries(monkeypatch):
    unblock = Event()
    calls = []

    def search_stub(query, *, deadline_seconds, **kwargs):
        calls.append((query, deadline_seconds))
        if query == "slow":
            unblock.wait(3)
        return {
            "schema_version": "supersearch.search.v1",
            "query": query,
            "status": "ok",
            "result_count": 1,
            "sources": [{"name": "ddg", "status": "completed", "result_count": 1}],
            "results": [{
                "url": f"https://example.test/{query}", "title": "title", "snippet": "",
                "rank": 1, "sources": ["ddg"],
            }],
        }

    monkeypatch.setattr(batch, "search", search_stub)
    started = time.monotonic()
    try:
        receipt = batch_search(
            ["fast", "slow", "unsent"], sources=["ddg"], deadline_seconds=0.5, workers=1
        )
        assert time.monotonic() - started < 1.5
        assert receipt["status"] == "partial"
        assert [row["status"] for row in receipt["queries"]] == ["ok", "timed_out", "not_started"]
        assert [query for query, _ in calls] == ["fast", "slow"]
        assert 0 < calls[1][1] < calls[0][1] < 0.5
        assert receipt["result_count"] == 1
        summary = project_batch_coverage(receipt)
        assert [q["coverage"] is None for q in summary["queries"]] == [False, True, True]
    finally:
        unblock.set()


def test_no_provider_calls_before_whole_batch_is_valid(monkeypatch):
    entered = Event()
    monkeypatch.setattr(batch, "search", lambda *args, **kwargs: entered.set())
    with pytest.raises(ValueError, match="non-empty"):
        batch_search(["valid", "   "], sources=["ddg"])
    with pytest.raises(ValueError, match="distinct"):
        batch_search(["valid", "valid  "], sources=["ddg"])
    assert not entered.is_set()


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
def test_int_deadline_beyond_float_range_is_rejected_before_provider_calls(
    monkeypatch, deadline, message
):
    entered = Event()
    started = []

    class RecordingThread(batch.Thread):
        def start(self):
            started.append(self)
            super().start()

    monkeypatch.setattr(batch, "search", lambda *args, **kwargs: entered.set())
    monkeypatch.setattr(batch, "Thread", RecordingThread)
    with pytest.raises(ValueError, match=message):
        batch_search(["q"], sources=["ddg"], deadline_seconds=deadline)
    # Workers run on threads: join them so a late provider call cannot be missed.
    for thread in started:
        thread.join(timeout=5)
    assert not entered.is_set()
    assert started == []


def test_batch_accepts_documented_maximum_deadline(monkeypatch):
    calls = []

    def recording_search(query, *, deadline_seconds, **kwargs):
        calls.append((query, deadline_seconds))
        return {"status": "ok", "results": []}

    monkeypatch.setattr(batch, "search", recording_search)
    receipt = batch_search(["q"], sources=["ddg"], deadline_seconds=3600)
    # The worker reported back before the deadline (status "ok" below), so the call is recorded.
    assert len(calls) == 1
    assert calls[0][0] == "q"
    assert 0 < calls[0][1] <= 3600  # the worker passes on the remaining batch time
    assert receipt["deadline_seconds"] == 3600
    assert receipt["queries"][0]["status"] == "ok"


def test_worker_exception_is_isolated_and_batch_cli_reports_partial(monkeypatch, capsys):
    private_message = "credentials=sk-test-synthetic-private-value"

    class SyntheticProviderError(RuntimeError):
        pass

    def search_stub(query, **kwargs):
        if query == "raises":
            raise SyntheticProviderError(private_message)
        return {
            "status": "ok",
            "results": [{
                "url": f"https://example.test/{query}",
                "title": f"{query} result",
                "snippet": "",
                "rank": 1,
                "sources": ["ddg"],
            }],
        }

    monkeypatch.setattr(batch, "search", search_stub)
    assert batch.main(["first", "raises", "last", "--sources", "ddg"]) == 0

    output = capsys.readouterr()
    receipt = json.loads(output.out)
    assert receipt["schema_version"] == "supersearch.batch.v1"
    assert receipt["status"] == "partial"
    assert [row["query"] for row in receipt["queries"]] == ["first", "raises", "last"]
    assert [row["status"] for row in receipt["queries"]] == ["ok", "failed", "ok"]
    assert receipt["queries"][0]["receipt"]["results"][0]["url"] == "https://example.test/first"
    assert receipt["queries"][2]["receipt"]["results"][0]["url"] == "https://example.test/last"
    assert receipt["queries"][1]["receipt"] is None
    assert {result["url"] for result in receipt["results"]} == {
        "https://example.test/first",
        "https://example.test/last",
    }
    observations = [
        (result["url"], observation["query_id"])
        for result in receipt["results"]
        for observation in result["observations"]
    ]
    assert sorted(observations) == [
        ("https://example.test/first", 1),
        ("https://example.test/last", 3),
    ]
    assert "SuperSearch batch query 2: SyntheticProviderError" in output.err
    assert private_message not in output.err


def test_batch_cli_keeps_receipt_stdout_clean_and_returns_failure(monkeypatch, capsys):
    def broken_provider(*args, **kwargs):
        print("provider output")
        raise OSError("source failed")

    monkeypatch.setattr(batch, "search", broken_provider)
    assert batch.main(["query", "--sources", "ddg"]) == 3
    output = capsys.readouterr()
    assert json.loads(output.out)["queries"][0] == {
        "id": 1, "query": "query", "status": "failed", "receipt": None,
    }
    assert "provider output" in output.err


def test_batch_all_empty_receipts_are_a_clean_no_results(monkeypatch):
    def search_stub(query, **kwargs):
        return {
            "schema_version": "supersearch.search.v1",
            "query": query,
            "status": "no_results",
            "result_count": 0,
            "sources": [{"name": "ddg", "status": "completed", "result_count": 0}],
            "results": [],
        }

    monkeypatch.setattr(batch, "search", search_stub)
    receipt = batch_search(["first", "second"], sources=["ddg"])

    assert receipt["status"] == "no_results"
    assert receipt["result_count"] == 0
    assert receipt["results"] == []
    assert [row["query"] for row in receipt["queries"]] == ["first", "second"]
    assert [row["status"] for row in receipt["queries"]] == ["no_results", "no_results"]
    assert [row["receipt"]["query"] for row in receipt["queries"]] == ["first", "second"]
    assert [row["receipt"]["status"] for row in receipt["queries"]] == ["no_results", "no_results"]


def test_batch_unavailable_query_is_not_reported_as_clean_empty(monkeypatch):
    def search_stub(query, **kwargs):
        if query == "broken":
            return {
                "schema_version": "supersearch.search.v1",
                "query": query,
                "status": "unavailable",
                "result_count": 0,
                "sources": [{"name": "ddg", "status": "failed", "result_count": 0, "diagnostics": ["boom"]}],
                "results": [],
            }
        return {
            "schema_version": "supersearch.search.v1",
            "query": query,
            "status": "no_results",
            "result_count": 0,
            "sources": [{"name": "ddg", "status": "completed", "result_count": 0}],
            "results": [],
        }

    monkeypatch.setattr(batch, "search", search_stub)
    receipt = batch_search(["empty", "broken", "also empty"], sources=["ddg"])

    assert receipt["status"] == "unavailable"
    assert receipt["result_count"] == 0
    assert receipt["results"] == []
    assert [row["query"] for row in receipt["queries"]] == ["empty", "broken", "also empty"]
    assert [row["status"] for row in receipt["queries"]] == ["no_results", "unavailable", "no_results"]
    assert [row["receipt"]["status"] for row in receipt["queries"]] == ["no_results", "unavailable", "no_results"]
    assert receipt["queries"][1]["receipt"]["sources"][0]["status"] == "failed"


def test_batch_cli_maps_clean_empty_to_zero_and_unavailable_to_three(monkeypatch, capsys):
    def no_results(query, **kwargs):
        return {
            "schema_version": "supersearch.search.v1",
            "query": query,
            "status": "no_results",
            "result_count": 0,
            "sources": [{"name": "ddg", "status": "completed", "result_count": 0}],
            "results": [],
        }

    monkeypatch.setattr(batch, "search", no_results)
    assert batch.main(["q1", "q2", "--sources", "ddg"]) == 0
    out = capsys.readouterr()
    receipt = json.loads(out.out)
    assert receipt["status"] == "no_results"
    assert receipt["result_count"] == 0
    assert [row["status"] for row in receipt["queries"]] == ["no_results", "no_results"]

    def unavailable(query, **kwargs):
        if query == "bad":
            return {
                "schema_version": "supersearch.search.v1",
                "query": query,
                "status": "unavailable",
                "result_count": 0,
                "sources": [{"name": "ddg", "status": "failed", "result_count": 0, "diagnostics": ["boom"]}],
                "results": [],
            }
        return no_results(query, **kwargs)

    monkeypatch.setattr(batch, "search", unavailable)
    assert batch.main(["ok", "bad", "--sources", "ddg"]) == 3
    out = capsys.readouterr()
    receipt = json.loads(out.out)
    assert receipt["status"] == "unavailable"
    assert receipt["result_count"] == 0
    assert [row["status"] for row in receipt["queries"]] == ["no_results", "unavailable"]


def test_root_batch_dispatch_uses_retrieval_exit(monkeypatch):
    def stop(status):
        raise SystemExit(status)

    monkeypatch.setattr(sys, "argv", ["supersearch", "batch", "q"])
    monkeypatch.setattr(batch, "main", lambda argv, exit_process: exit_process(3 if argv == ["q"] else 2))
    monkeypatch.setattr(root_cli.os, "_exit", stop)
    with pytest.raises(SystemExit) as exit:
        root_cli.main()
    assert exit.value.code == 3


def test_query_thread_delayed_past_deadline_remains_not_started(monkeypatch):
    class DelayedThread:
        def __init__(self, target, args, daemon):
            assert daemon

        def start(self):
            pass  # The scheduler never runs our worker within the batch deadline.

    monkeypatch.setattr(batch, "Thread", DelayedThread)
    receipt = batch_search(["q"], sources=["ddg"], deadline_seconds=0.05)
    assert receipt["queries"][0]["status"] == "not_started"
    assert receipt["status"] == "unavailable"


def test_batch_coverage_offline_projection(monkeypatch, tmp_path, capsys):
    from io import StringIO

    from supersearch.receipt_coverage import main, project_coverage

    def search_source(query, *, source_statuses, **kwargs):
        source_statuses.append(
            {"name": "ddg", "status": "completed", "result_count": 1, "diagnostics": ["private"]}
        )
        return [SearchResult("private", "https://example.test/private", "private", sources=["ddg"])]

    monkeypatch.setattr("supersearch.product.search_all", search_source)
    receipt = batch_search(["private one", "private two"], sources=["ddg"])
    expected = {
        "schema_version": "supersearch.batch-coverage.v1",
        "status": "ok",
        "result_count": 1,
        "queries": [
            {"id": row["id"], "status": "ok", "coverage": project_coverage(row["receipt"])}
            for row in receipt["queries"]
        ],
    }
    def unexpected_search(*args, **kwargs):
        pytest.fail("offline projection called a search provider")

    monkeypatch.setattr("supersearch.product.search_all", unexpected_search)
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(receipt), encoding="utf-8")
    assert main(["--batch", str(path)]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out) == expected
    assert "private" not in output.out and not output.err
    assert main([str(path)]) == 2
    assert not capsys.readouterr().out

    for index, state in enumerate(("not_started", "timed_out", "failed"), 3):
        receipt["queries"].append(
            {"id": index, "query": state, "status": state, "receipt": None}
        )
        expected["queries"].append({"id": index, "status": state, "coverage": None})
    expected["status"] = receipt["status"] = "partial"
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(receipt)))
    assert main(["--batch", "-"]) == 0
    assert json.loads(capsys.readouterr().out) == expected

    first = receipt["queries"][0]
    duplicate = dict(first, id=2)
    with pytest.raises(ValueError, match="Invalid batch query"):
        project_batch_coverage(dict(receipt, queries=[first, duplicate]))

    for target, key, value in [
        (receipt, "status", "ok"),
        (receipt, "result_count", True),
        (receipt["results"][0], "url", "private"),
        (first, "id", True),
        (first, "status", "failed"),
        (first, "query", "private two"),
        (first["receipt"], "query", "private mismatched"),
        (first["receipt"]["sources"][0], "name", "private"),
        (receipt["queries"][-1], "status", "private"),
    ]:
        old = target[key]
        target[key] = value
        monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(receipt)))
        assert main(["--batch", "-"]) == 2
        output = capsys.readouterr()
        assert not output.out and "private" not in output.err
        target[key] = old


@pytest.mark.parametrize(
    ("early_ranks", "late_ranks", "tie"),
    [
        ((1, 7, 2), (7, 2, 1), True),  # same ranks in different orders
        ((3, 3, 3, 18), (5, 5, 5, 10), True),  # both give 11/182
        ((2, 7, 10, 12), (4, 5, 8, 14), False),  # later URL leads by 2.68e-9
    ],
)
def test_fusion_respects_exact_ties_and_small_differences(early_ranks, late_ranks, tie):
    rows = []
    for query_id, (early, late) in enumerate(zip(early_ranks, late_ranks), 1):
        results = []
        for rank in range(1, max(early, late) + 1):
            name = {early: "z-first", late: "a-later"}.get(rank, f"other-{query_id}-{rank}")
            results.append({
                "url": f"https://example.test/{name}",
                "title": name,
                "snippet": "",
                "rank": rank,
                "sources": ["ddg"],
            })
        rows.append({"id": query_id, "receipt": {"results": results}})

    first, second, *_ = batch._merge_results(rows)
    if tie:
        assert [first["title"], second["title"]] == ["z-first", "a-later"]
        assert first["score"] == second["score"]
    else:
        assert [first["title"], second["title"]] == ["a-later", "z-first"]
        assert first["score"] > second["score"]
    assert isinstance(first["score"], float)
    expected = early_ranks if tie else late_ranks
    assert [r["rank"] for r in first["observations"]] == list(expected)
