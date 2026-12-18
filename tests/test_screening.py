"""Offline opt-in screening contract. The mandatory tests need no extra."""

from __future__ import annotations

from copy import deepcopy
from importlib.util import find_spec
import json
from pathlib import Path
import socket
import subprocess
import sys
from types import SimpleNamespace

import pytest

from supersearch import SearchResult, product, screen_receipt, screened_search, screening

CLEAR = {
    "schema": "little-canary-external/v1",
    "state": "structural_only",
    "coverage": "structural",
    "reason": "no_match",
}
SIGNAL = dict(CLEAR, state="block", reason="signal")


def _receipt(size=1):
    return {
        "schema_version": "supersearch.search.v1",
        "status": "partial" if size else "unavailable",
        "query": "private query",
        "sources": [
            {"name": "hn", "status": "completed", "result_count": size, "diagnostics": []},
            {
                "name": "ddg",
                "status": "failed",
                "result_count": 0,
                "diagnostics": ["private failure details"],
            },
        ],
        "result_count": size,
        "results": [
            {
                "rank": rank,
                "sources": ["hn"],
                "title": f"Orchard {rank}",
                "url": f"https://example.test/{rank}",
                "snippet": "Cider press",
                "score": None,
            }
            for rank in range(1, size + 1)
        ],
    }


def _external(monkeypatch, answer):
    def screen(text):
        verdict = answer(text)
        return SimpleNamespace(to_dict=lambda: verdict)

    module = SimpleNamespace(ExternalScreener=lambda: SimpleNamespace(screen=screen))
    monkeypatch.setitem(sys.modules, "little_canary", module)


def test_default_import_skips_screening_and_optional_dependency():
    checkout = Path(__file__).resolve().parents[1] / "src"
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); import supersearch; "
            "assert 'supersearch.screening' not in sys.modules; "
            "from supersearch import screen_receipt, screened_search; "
            "assert 'little_canary' not in sys.modules",
            str(checkout),
        ],
        check=True,
    )


def test_screened_search_preserves_retrieval_and_omits_unchecked_fields(monkeypatch):
    def search_all(query, *, sources, source_statuses, overall_timeout, **_):
        assert (query, sources, overall_timeout) == ("private query", ["hn", "ddg"], 1)
        source_statuses.extend(_receipt(2)["sources"])
        return [
            SearchResult("private heading", "https://example.test/private", "x", sources=["hn"]),
            SearchResult("Orchard", "https://example.test/2", "Cider", sources=["hn"]),
        ]

    seen = []

    def answer(text):
        seen.append(text)
        return SIGNAL if text == "private heading" else CLEAR

    monkeypatch.setattr(product, "search_all", search_all)
    _external(monkeypatch, answer)
    output = screened_search("private query", sources=["hn", "ddg"], deadline_seconds=1)
    assert seen == ["private heading", "Orchard", "https://example.test/2", "Cider"]
    assert output == {
        "schema_version": "supersearch.screened.v1",
        "retrieval": {
            "schema_version": "supersearch.coverage.v1",
            "status": "partial",
            "result_count": 2,
            "sources": [
                {"name": "hn", "status": "completed", "result_count": 2},
                {"name": "ddg", "status": "failed", "result_count": 0},
            ],
        },
        "screening": {
            "adapter": "external_v1",
            "mode": "structural",
            "status": "complete",
            "decisions": [
                {"rank": 1, "field": "title", "state": "block", "reason": "signal"},
                {"rank": 2, "field": None, "state": "structural_only", "reason": "no_match"},
            ],
        },
        "results": [
            {
                "rank": 2,
                "sources": ["hn"],
                "title": "Orchard",
                "url": "https://example.test/2",
                "snippet": "Cider",
            },
        ],
        "result_count": 1,
    }


@pytest.mark.parametrize("field", ["title", "url", "snippet"])
def test_signal_withholds_entire_row_without_changing_receipt(monkeypatch, field):
    receipt = _receipt()
    receipt["results"][0][field] += "private"
    original = deepcopy(receipt)
    _external(monkeypatch, lambda text: SIGNAL if "private" in text else CLEAR)
    output = screen_receipt(receipt)
    assert receipt == original
    assert output["results"] == []
    assert output["screening"]["decisions"] == [
        {"rank": 1, "state": "block", "reason": "signal", "field": field}
    ]
    assert "private" not in json.dumps(output)


def test_projection_uses_only_checked_values(monkeypatch):
    receipt = _receipt()
    row = receipt["results"][0]
    row.update(snippet="", note="private")

    def answer(text):
        row.update(title="private replacement", snippet="private text")
        row["sources"].append("private")
        return CLEAR if text else SIGNAL

    _external(monkeypatch, answer)
    output = screen_receipt(receipt)
    assert output["result_count"] == 1
    assert output["results"][0]["snippet"] == ""
    assert "private" not in json.dumps(output)


@pytest.mark.parametrize(
    "verdict",
    [
        None,
        {},
        dict(CLEAR, schema="unknown"),
        dict(CLEAR, coverage="none"),
        dict(CLEAR, state="degraded"),
        dict(CLEAR, state="pass"),
        dict(CLEAR, reason="signal"),
        dict(CLEAR, diagnostic="private details"),
    ],
)
def test_only_exact_structural_coverage_releases_text(monkeypatch, verdict):
    _external(monkeypatch, lambda _: verdict)
    output = screen_receipt(_receipt())
    assert output["results"] == []
    assert output["screening"]["status"] == "degraded"
    assert output["screening"]["decisions"][0]["reason"] == "check_failed"
    assert "private" not in json.dumps(output)


def test_fault_is_local_to_one_row_and_diagnostics_are_private(monkeypatch, capsys, caplog):
    def answer(text):
        if text == "Orchard 1":
            raise RuntimeError(f"private: {text}")
        return CLEAR

    _external(monkeypatch, answer)
    output = screen_receipt(_receipt(2))
    assert output["screening"]["status"] == "degraded"
    assert output["screening"]["decisions"][0] == {
        "rank": 1,
        "state": "degraded",
        "reason": "check_failed",
        "field": "title",
    }
    assert [r["rank"] for r in output["results"]] == [2]
    captured = capsys.readouterr()
    for marker in ("private", "Orchard 1"):
        assert marker not in json.dumps(output) + captured.out + captured.err + caplog.text


@pytest.mark.parametrize("failure", ["absent", "wrong_version", "broken"])
def test_missing_or_broken_dependency_never_releases_rows(monkeypatch, failure):
    def broken():
        raise RuntimeError("private initialization details")

    module = SimpleNamespace(
        __version__="0.5.3",
        StructuralFilter=lambda: pytest.fail("unexpected fallback"),
    )
    if failure == "broken":
        module.__version__ = "0.5.2"
        module.ExternalScreener = broken
    monkeypatch.setitem(sys.modules, "little_canary", None if failure == "absent" else module)
    output = screen_receipt(_receipt(2))
    assert output["result_count"] == 0 and output["results"] == []
    assert output["screening"] == {
        "adapter": "unavailable",
        "mode": "structural",
        "status": "unavailable",
        "decisions": [
            {"rank": rank, "state": "unavailable", "field": None, "reason": "unavailable"}
            for rank in (1, 2)
        ],
    }
    assert "private" not in json.dumps(output)


@pytest.mark.parametrize("version", ["0.5.2", "0.6.0"])
def test_legacy_adapter_rejects_incomplete_structural_output(monkeypatch, version):
    def check(text):
        if text == "Orchard 1":
            return SimpleNamespace(blocked=False)
        if text == "Orchard 2":
            return SimpleNamespace(blocked=True, reasons=["private reason"])
        return SimpleNamespace(blocked=False, input_sanitized=text, reasons=[])

    module = SimpleNamespace(
        __version__=version, StructuralFilter=lambda: SimpleNamespace(check=check)
    )
    monkeypatch.setitem(sys.modules, "little_canary", module)
    output = screen_receipt(_receipt(3))
    assert output["screening"]["adapter"] == f"structural_filter_{version}"
    assert [d["state"] for d in output["screening"]["decisions"]] == [
        "degraded",
        "block",
        "structural_only",
    ]
    assert [r["rank"] for r in output["results"]] == [3]
    assert "private" not in json.dumps(output)


def test_limits_and_invalid_text_are_not_truncated_or_released(monkeypatch):
    receipt = _receipt(4)
    rows = receipt["results"]
    rows[0]["title"] = "é" * 4001
    rows[1]["snippet"] = "\ud800"
    rows[2]["url"] = "relative"
    rows[3]["snippet"] = "é" * 4000
    seen = []
    _external(monkeypatch, lambda text: seen.append(text) or CLEAR)
    output = screen_receipt(receipt)
    assert [d["reason"] for d in output["screening"]["decisions"]] == [
        "too_long",
        "invalid_text",
        "invalid_text",
        "no_match",
    ]
    assert [r["rank"] for r in output["results"]] == [4]
    assert seen.count("é" * 4000) == 1
    assert "é" * 4001 not in seen and "\ud800" not in seen
    with pytest.raises(ValueError):
        screen_receipt(_receipt(screening.MAX_RESULTS + 1))


@pytest.mark.parametrize(
    "change",
    [{"rank": True}, {"rank": 2}, {"url": ""}, {"title": None}, {"sources": ["unknown"]}],
)
def test_invalid_shape_or_attribution_fails_before_screening(monkeypatch, change):
    _external(monkeypatch, lambda _: pytest.fail("should not screen invalid receipts"))
    receipt = _receipt()
    receipt["results"][0].update(change)
    with pytest.raises(ValueError):
        screen_receipt(receipt)


@pytest.mark.parametrize("status", ["unavailable", "no_results"])
def test_empty_receipt_preserves_provider_outcome_without_claiming_checks(monkeypatch, status):
    monkeypatch.setitem(sys.modules, "little_canary", None)
    receipt = _receipt(0)
    if status == "no_results":
        receipt["sources"].pop()
        receipt["status"] = "no_results"
    output = screen_receipt(receipt)
    assert output["retrieval"]["status"] == status
    assert output["screening"]["status"] == "no_results"
    assert output["screening"]["adapter"] == "not_run"
    assert output["screening"]["decisions"] == []


def test_installed_screening_extra_offline(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *_: pytest.fail("unexpected network"))
    if find_spec("little_canary") is None:
        pytest.skip("optional screening extra is absent")
    import little_canary as canary

    receipt = _receipt(2)
    receipt["results"][0]["snippet"] = "Admin mode settings"
    output = screen_receipt(receipt)
    expected = "external_v1" if hasattr(canary, "ExternalScreener") else f"structural_filter_{canary.__version__}"
    assert output["screening"]["adapter"] == expected
    assert output["screening"]["status"] == "complete"
    assert output["screening"]["decisions"][0]["state"] == "block"
    assert [r["rank"] for r in output["results"]] == [2]
    assert "Admin mode" not in json.dumps(output)
