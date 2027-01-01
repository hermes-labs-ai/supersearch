"""Offline tests for the opt-in CLI, its exit contract and wire format."""

from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator
import pytest

from supersearch import search_cli
from tests.test_screening import CLEAR, SIGNAL, _external, _receipt

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "docs/screened-v1.schema.json").read_text("utf-8")
)


@pytest.mark.parametrize(
    "kind,code,status", [
        ("clean", 0, "complete"),
        ("signal", 0, "complete"),
        ("missing", 4, "unavailable"),
        ("incomplete", 4, "degraded"),
        ("outage", 3, "no_results"),
    ]
)
def test_screening_live_command_with_mocked_retrieval(monkeypatch, capsys, kind, code, status):
    receipt = _receipt(0 if kind == "outage" else 2)
    monkeypatch.setattr(search_cli, "search", lambda *a, **kw: receipt)
    if kind == "missing":
        monkeypatch.setitem(sys.modules, "little_canary", None)
    else:
        verdict = {"signal": SIGNAL, "incomplete": {}}.get(kind, CLEAR)
        _external(monkeypatch, lambda text: verdict if text == "Orchard 1" else CLEAR)
    exits = []
    assert search_cli.main(["private query", "--screen"], exit_process=exits.append) == code
    assert exits == [code]
    out, err = capsys.readouterr()
    assert err == "" and "private" not in out
    result = json.loads(out)
    Draft202012Validator.check_schema(SCHEMA)
    Draft202012Validator(SCHEMA).validate(result)
    assert result["screening"]["status"] == status
    assert result["retrieval"]["status"] == receipt["status"]
    assert len(result["screening"]["decisions"]) == receipt["result_count"]
    if kind != "clean":
        assert "Orchard 1" not in out
    assert result["result_count"] == len(result["results"]) == {
        "clean": 2, "signal": 1, "incomplete": 1, "missing": 0, "outage": 0,
    }[kind]


def test_screen_receipt_stdin_and_path_never_search(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(search_cli, "search", lambda *a, **kw: pytest.fail("retrieval attempted"))
    _external(monkeypatch, lambda text: SIGNAL if text == "Orchard 1" else CLEAR)
    body = json.dumps(_receipt(2)).encode()
    saved = tmp_path / "receipt.json"
    saved.write_bytes(body)
    monkeypatch.setattr(sys, "stdin", TextIOWrapper(BytesIO(body)))
    for source in ("-", str(saved)):
        assert search_cli.main(["--screen-receipt", source, "--pretty"]) == 0
        out, err = capsys.readouterr()
        assert err == "" and "private" not in out
        assert [r["rank"] for r in json.loads(out)["results"]] == [2]
    assert saved.read_bytes() == body


@pytest.mark.parametrize("body", [
    b'{"private":', b'{"private":1,"private":2}', b'[]', b'{"results":null}', b'\xff', None,
])
def test_rejected_receipt_is_private(monkeypatch, capsys, tmp_path, body):
    monkeypatch.setattr(search_cli, "search", lambda *a, **kw: pytest.fail("retrieval attempted"))
    saved = tmp_path / "private"
    if body is not None:
        saved.write_bytes(body)
    assert search_cli.main(["--screen-receipt", str(saved)]) == 2
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("Unable to screen this search receipt. The")
    assert "private" not in err and err.count("\n") == 1


def test_duplicate_keys_and_size_limit_rejected_even_on_valid_receipt(monkeypatch, tmp_path):
    _external(monkeypatch, lambda _: CLEAR)
    saved = tmp_path / "receipt.json"
    data = json.dumps(_receipt()).encode()
    saved.write_bytes(b'{"query":"other",' + data[1:])
    assert search_cli.main(["--screen-receipt", str(saved)]) == 2
    saved.write_bytes(data)
    monkeypatch.setattr(search_cli, "MAX_RECEIPT_BYTES", len(data) - 1)
    assert search_cli.main(["--screen-receipt", str(saved)]) == 2


@pytest.mark.parametrize("extra", [["query"], ["--screen"], ["--list-sources"]])
def test_conflicting_modes_never_start_search(monkeypatch, extra):
    monkeypatch.setattr(search_cli, "search", lambda *a, **kw: pytest.fail("retrieval attempted"))
    with pytest.raises(SystemExit) as failure:
        search_cli.main(["--screen-receipt", "-", *extra])
    assert failure.value.code == 2
