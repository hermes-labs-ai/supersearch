"""Run the example against real recordings and synthetic source changes."""

import json
from pathlib import Path
import socket

import pytest

from examples import compare_receipts as example

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "product_evaluation/results/live-final"
BASELINE = PACK / "Q2.parallel.json"
CANDIDATE = PACK / "Q2.serial.json"


def invoke(capsys, baseline, candidate, *flags, code=0):
    assert example.main([str(baseline), str(candidate), *flags]) == code
    out, err = capsys.readouterr()
    assert "PRIVATE" not in out + err
    if code == 2:
        assert not out and err
        return err
    assert not err
    return json.loads(out)


def test_recordings_and_exit_policy(capsys, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("comparing receipts must stay offline")

    monkeypatch.setattr(socket, "socket", no_network)
    report = invoke(capsys, BASELINE, CANDIDATE)
    assert report == invoke(capsys, BASELINE, CANDIDATE, "--fail-on-loss", code=1)
    assert report["lost_completion"] == ["arxiv"]
    assert report["url_counts"] == {"shared": 9, "added": 0, "removed": 3}
    assert report["changed_settings"] == ["mode", "deadline_enforced"]
    assert report["baseline_status"] == "ok"
    assert report["candidate_status"] == "partial"
    assert report["sources"][0] == {
        "name": "arxiv",
        "baseline": {"status": "completed", "result_count": 3},
        "candidate": {"status": "failed", "result_count": 0},
    }
    recovery = invoke(capsys, CANDIDATE, BASELINE, "--fail-on-loss")
    assert not recovery["lost_completion"]
    assert recovery["url_counts"] == {"shared": 9, "added": 3, "removed": 0}
    assert "different queries" in invoke(capsys, BASELINE, PACK / "Q1.serial.json", code=2)


def save(directory, name, receipt):
    path = directory / f"PRIVATE {name}.json"
    path.write_text(json.dumps(receipt), encoding="utf-8")
    return path


def test_disappearing_completed_source_can_leave_two_ok_receipts(tmp_path, capsys):
    # In Q1, HN completed with zero matches. Omitting it changes no URL.
    baseline = PACK / "Q1.parallel.json"
    data = json.loads(baseline.read_text(encoding="utf-8"))
    data["sources"] = [s for s in reversed(data["sources"]) if s["name"] != "hn"]
    candidate = save(tmp_path, "omitted", data)
    report = invoke(capsys, baseline, candidate, "--fail-on-loss", code=1)
    assert report["baseline_status"] == report["candidate_status"] == "ok"
    assert report["url_counts"] == {"shared": 6, "added": 0, "removed": 0}
    assert report["lost_completion"] == ["hn"]
    assert report["sources"][-1]["candidate"] is None
    assert not invoke(capsys, candidate, baseline, "--fail-on-loss")["lost_completion"]


@pytest.mark.parametrize("status", ["timed_out", "degraded", "completed"])
def test_source_status_not_count_drives_failure(tmp_path, capsys, status):
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    data["query"] = "PRIVATE query"
    data["results"] = [
        dict(
            data["results"][0],
            title="PRIVATE",
            snippet="PRIVATE",
            url="https://PRIVATE/",
            sources=["ddg", "hn"],
        )
    ]
    data["result_count"] = 1
    data["sources"] = data["sources"][:2]
    for row in data["sources"]:
        row.update(result_count=1, diagnostics=["PRIVATE"])
    before = save(tmp_path, "before", data)
    if status != "degraded":
        data["sources"][1]["result_count"] = 0
        data["results"][0]["sources"] = ["ddg"]
    data["sources"][1]["status"] = status
    data["status"] = "ok" if status == "completed" else "partial"
    after = save(tmp_path, "after", data)
    lost = status != "completed"
    report = invoke(capsys, before, after, "--fail-on-loss", code=int(lost))
    assert report["lost_completion"] == (["hn"] if lost else [])
    assert report["url_counts"] == {"shared": 1, "added": 0, "removed": 0}
    assert not invoke(capsys, after, after, "--fail-on-loss")["lost_completion"]


@pytest.mark.parametrize(
    "bad",
    [
        "duplicate",
        "unknown",
        "count",
        "failed",
        "url",
        "mode",
        "deadline",
        "provenance",
    ],
)
def test_invalid_fields_do_not_produce_a_report(tmp_path, capsys, bad):
    data = json.loads(CANDIDATE.read_text(encoding="utf-8"))
    changes = {
        "duplicate": (data["results"][1], "url", data["results"][0]["url"]),
        "unknown": (data["sources"][0], "name", "PRIVATE"),
        "count": (data["sources"][0], "result_count", 0),
        "failed": (data["sources"][-1], "result_count", 1),
        "url": (data["results"][0], "url", " "),
        "mode": (data["execution"], "mode", "PRIVATE"),
        "deadline": (data["execution"], "deadline_seconds", True),
        "provenance": (data["results"][0], "sources", [["PRIVATE"]]),
    }
    obj, key, value = changes[bad]
    obj[key] = value
    assert "candidate" in invoke(capsys, BASELINE, save(tmp_path, bad, data), code=2)


def test_invalid_input_never_prints_the_path_or_payload(tmp_path, capsys):
    bad = tmp_path / "PRIVATE.json"
    assert "baseline" in invoke(capsys, bad, BASELINE, code=2)
    valid = BASELINE.read_bytes()
    duplicate = b'{"query":"PRIVATE",' + valid[valid.index(b"{") + 1:]
    invalid_number = b'{"ignored":NaN,' + valid[valid.index(b"{") + 1:]
    for raw in (b"PRIVATE", b"\xff", duplicate, invalid_number):
        bad.write_bytes(raw)
        assert "baseline" in invoke(capsys, bad, BASELINE, code=2)
