"""Verify the download runs outside the checkout with only the standard library."""

from hashlib import sha256
import json
import subprocess
import sys
from zipfile import ZipFile

import pytest

from supersearch import product, receipt_coverage
from tests.test_compare_receipts import BASELINE, CANDIDATE, ROOT, batch_receipt, invoke, save


def test_portable_sources_match_provider_registry():
    assert receipt_coverage.SOURCE_NAMES == tuple(product.available_sources())


def build(directory):
    subprocess.run(
        [sys.executable, "-I", "-S", ROOT / "scripts/build_compare.py", directory],
        cwd=directory.parent,
        check=True,
        timeout=15,
    )
    return directory / "compare.pyz"


def test_reproducible_download_contains_only_reviewed_sources(tmp_path):
    app = build(tmp_path / "first")
    second = tmp_path / "second"
    second.mkdir()
    assert app.read_bytes() == build(second).read_bytes()
    digest = sha256(app.read_bytes()).hexdigest()
    assert (app.parent / "compare.pyz.sha256").read_bytes() == f"{digest}  compare.pyz\n".encode()

    guide = (ROOT / "docs/AGENT-INTEGRATION.md").read_text(encoding="utf-8")
    assert f'digest == "{digest}"' in guide

    files = {
        "__main__.py": (ROOT / "examples/compare_receipts.py").read_bytes(),
        "supersearch/__init__.py": b"",
        "supersearch/receipt_coverage.py": (
            ROOT / "src/supersearch/receipt_coverage.py"
        ).read_bytes(),
        "LICENSE": (ROOT / "LICENSE").read_bytes(),
    }
    with ZipFile(app) as archive:
        assert sorted(archive.namelist()) == sorted(files)
        for name, content in files.items():
            assert archive.read(name) == content
            assert archive.getinfo(name).date_time == (1980, 1, 1, 0, 0, 0)


@pytest.mark.parametrize("existing", ["compare.pyz", "compare.pyz.sha256"])
def test_build_preserves_existing_download(tmp_path, existing):
    path = tmp_path / existing
    path.write_bytes(b"previous download")
    with pytest.raises(subprocess.CalledProcessError):
        build(tmp_path)
    assert path.read_bytes() == b"previous download"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("case, code", [("single", 1), ("batch", 1), ("recovery", 0), ("bad", 2)])
def test_isolated_download_matches_example(tmp_path, capsys, case, code):
    app = build(tmp_path / "download")
    before, after = BASELINE, CANDIDATE
    flags = ["--fail-on-loss"]
    if case != "single":
        flags.append("--batch")
        queries = ["PRIVATE first", "PRIVATE second"]
        before = save(tmp_path, "before", batch_receipt(*queries))
        after = save(tmp_path, "after", batch_receipt(*queries, missing="not_started"))
        if case == "recovery":
            before, after = after, before
        elif case == "bad":
            after.write_text("PRIVATE invalid JSON", encoding="utf-8")

    expected = invoke(capsys, before, after, *flags, code=code)
    result = subprocess.run(
        [sys.executable, "-I", "-S", app, *flags, before, after],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == code
    assert "PRIVATE" not in result.stdout + result.stderr
    if code == 2:
        assert result.stdout == "" and result.stderr == expected
    else:
        assert result.stderr == "" and json.loads(result.stdout) == expected
