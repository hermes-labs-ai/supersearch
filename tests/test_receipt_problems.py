"""What the two offline commands say about a receipt that they cannot use."""

import json
import os
import sys
from io import BytesIO, TextIOWrapper
from pathlib import Path

import pytest

from supersearch import receipt_coverage, search_cli

RECEIPT = {
    "schema_version": "supersearch.search.v1", "query": "secret", "status": "ok", "result_count": 1,
    "results": [{"rank": 1, "title": "secret", "url": "https://secret.example", "snippet": "", "sources": ["hn"]}],
    "sources": [{"name": "hn", "status": "completed", "result_count": 1}],
}
COMMANDS = {
    "coverage": (lambda path: receipt_coverage.main([path]),
                 "Unable to project coverage from the supplied search receipt."),
    "screen": (lambda path: search_cli.main(["--screen-receipt", path]),
               "Unable to screen this search receipt."),
}
both = pytest.mark.parametrize("command", COMMANDS)


def _said(capsys, command, path):
    run, first = COMMANDS[command]
    assert run(str(path)) == 2
    out, err = capsys.readouterr()
    assert out == "" and err.startswith(first + " ") and err.count("\n") == 1 and "secret" not in err
    return err.removeprefix(first + " ").rstrip("\n")


def _without(field):
    return {key: value for key, value in RECEIPT.items() if key != field}


@both
@pytest.mark.parametrize(("body", "reason"), [
    (b"", "The file is not JSON: it is empty."),
    (b"secret", "The file is not JSON: the error is at line 1, column 1."),
    (b'{"a": 1,\n "secret', "The file is not JSON: the error is at line 2, column 2."),
    (b'"\xff"', "The file is not JSON: it is not UTF-8 text."),
    (b"[" * 200_000, "The file holds JSON that cannot be read, for example nested too deeply."),
    (b"[]", "The file is not a valid receipt: it is not a JSON object."),
    (b'{"secret": 1}', "The file is not a valid receipt: it lacks schema_version, status, result_count, "
                       "results, sources."),
    ({**RECEIPT, "schema_version": "secret"},
     "The file is not a valid receipt: its schema_version is not supersearch.search.v1."),
    (_without("status"), "The file is not a valid receipt: it lacks status."),
    ({**RECEIPT, "sources": [{"name": "hn", "secret": 1}]},
     "The file is not a valid receipt: source 1 lacks status, result_count."),
    ({**RECEIPT, "sources": [{"name": "secret", "status": "completed", "result_count": 1}]},
     "The file is not a valid receipt: source 1 has an unknown or repeated name, an unknown status or an "
     "invalid result_count."),
    ({**RECEIPT, "result_count": 2},
     "The file is not a valid receipt: its result_count is not the number of its results."),
    ({**RECEIPT, "status": "partial"},
     "The file is not a valid receipt: its status does not fit its sources and results."),
])
def test_the_reason_is_named_without_the_contents(tmp_path, capsys, command, body, reason):
    path = tmp_path / "secret.json"
    path.write_bytes(body if isinstance(body, bytes) else json.dumps(body).encode())
    assert _said(capsys, command, path) == reason


@both
def test_a_missing_file_and_a_folder_are_named(tmp_path, capsys, command):
    assert _said(capsys, command, tmp_path / "secret.json") == "There is no file at this path."
    if os.name != "nt":
        assert _said(capsys, command, tmp_path) == "This path is a folder, not a file."


@both
def test_an_unreadable_file_is_named(monkeypatch, tmp_path, capsys, command):
    def refuse(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied", "secret.json")

    monkeypatch.setattr("pathlib.Path.open", refuse)
    assert _said(capsys, command, "secret.json") == "The file cannot be read: Permission denied."


@both
def test_standard_input_is_not_called_a_file(monkeypatch, capsys, command):
    monkeypatch.setattr(sys, "stdin", TextIOWrapper(BytesIO(b"")))
    assert _said(capsys, command, "-") == "The input is not JSON: it is empty."


def test_screening_names_a_missing_result_field(tmp_path, capsys):
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps({**RECEIPT, "results": [{"rank": 1, "url": "https://secret.example"}]}))
    assert _said(capsys, "screen", path) == (
        "The file is not a valid receipt: result 1 lacks sources, title, snippet."
    )


def test_a_batch_names_the_query(tmp_path, capsys):
    row = {"id": 1, "query": "secret", "status": "ok", "receipt": {"secret": 1}}
    batch = {"schema_version": "supersearch.batch.v1", "status": "ok", "queries": [row],
             "result_count": 0, "results": []}
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(batch))
    assert receipt_coverage.main(["--batch", str(path)]) == 2
    err = capsys.readouterr().err
    assert "in the receipt of query 1, it lacks schema_version, status," in err and "secret" not in err


@both
def test_standard_input_has_to_be_utf_8(monkeypatch, capsys, command):
    body = json.dumps(RECEIPT).encode().replace(b'"query": "secret"', b'"query": "secret\xff"')
    # Python reads standard input like this in the C locale.
    monkeypatch.setattr(sys, "stdin", TextIOWrapper(BytesIO(body), "utf-8", "surrogateescape"))
    assert _said(capsys, command, "-") == "The input is not JSON: it is not UTF-8 text."


def test_the_changelog_names_what_python_callers_see():
    with pytest.raises(ValueError) as error:
        receipt_coverage.project_coverage({})
    changes = (Path(__file__).resolve().parents[1] / "docs/DISTRIBUTION.md").read_text("utf-8")
    assert f"‘{error.value}’" in changes
