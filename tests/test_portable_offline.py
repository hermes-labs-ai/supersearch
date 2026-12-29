"""Check the offline kit against the recorded searches and standalone tools."""

from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "public-demo/compare.html"
RECORDINGS = ROOT / "product_evaluation/results/live-final"
KIT = "supersearch-offline"
pytestmark = pytest.mark.skipif(not PAGE.is_file(), reason="Pages demo excluded from the sdist")


def build(script, directory):
    subprocess.run(
        [sys.executable, "-I", "-S", ROOT / f"scripts/build_{script}.py", directory],
        cwd=directory.parent,
        check=True,
        timeout=15,
    )


def test_offline_download_matches_standalone_files(tmp_path):
    standalone = tmp_path / "standalone"
    build("compare", standalone)
    build("reading_list", standalone)
    site = tmp_path / "site"
    build("offline", site)
    files = {
        "START.html": (site / "START.html").read_bytes(),
        "compare.html": PAGE.read_bytes(),
        "Q2.parallel.json": (RECORDINGS / "Q2.parallel.json").read_bytes(),
        "Q2.serial.json": (RECORDINGS / "Q2.serial.json").read_bytes(),
    }
    for name in ("compare.pyz", "reading-list.mjs"):
        for suffix in ("", ".sha256"):
            files[name + suffix] = (standalone / (name + suffix)).read_bytes()

    start = files["START.html"]
    _, scripts = files["compare.html"].split(b'<script id="comparison">')
    body, end, _ = scripts.partition(b"</script>")
    assert end and body.strip() and start.count(body) == 1
    for mode in ("parallel", "serial"):
        tag = f'<script type="application/json" id="{mode}">'.encode("ascii")
        _, scripts = start.split(tag)
        embedded, end, _ = scripts.partition(b"</script>")
        raw = files[f"Q2.{mode}.json"]
        assert end and embedded.strip() == raw.replace(b"<", rb"\u003c").strip()

    archive = f"{KIT}.zip"
    assert {p.name for p in site.iterdir()} == {*files, archive, archive + ".sha256"}
    for name, content in files.items():
        assert (site / name).read_bytes() == content

    files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    sums = [f"{sha256(data).hexdigest()}  {name}" for name, data in files.items()]
    with ZipFile(site / archive) as bundle:
        names = [f"{KIT}/{name}" for name in files] + [f"{KIT}/SHA256SUMS"]
        assert sorted(bundle.namelist()) == sorted(names)
        for name, content in files.items():
            assert bundle.read(f"{KIT}/{name}") == content
        manifest = bundle.read(f"{KIT}/SHA256SUMS").decode("ascii")
        assert sorted(manifest.splitlines()) == sorted(sums)


def test_reproducible_offline_archive_matches_guide(tmp_path):
    name = f"{KIT}.zip"
    first, second = tmp_path / "first", tmp_path / "second"
    build("offline", first)
    build("offline", second)
    data = (first / name).read_bytes()
    assert (second / name).read_bytes() == data
    digest = sha256(data).hexdigest()
    for directory in (first, second):
        assert (directory / f"{name}.sha256").read_bytes() == f"{digest}  {name}\n".encode("ascii")
    guide = (ROOT / "docs/AGENT-INTEGRATION.md").read_text(encoding="utf-8")
    assert digest in guide


def test_timeout_guide_distinguishes_a_read_timeout_from_the_recorded_connection_timeout(mocker):
    from requests.exceptions import ReadTimeout

    from supersearch import sources

    mocker.patch.object(sources, "_ARXIV_LAST_REQUEST", None)
    mocker.patch.object(sources.requests, "get", side_effect=ReadTimeout("Read timed out."))
    statuses = []
    sources.search_all("SQLite", sources=["arxiv"], parallel=False, source_statuses=statuses)
    (arxiv,) = statuses
    assert (arxiv["status"], arxiv["result_count"]) == ("failed", 0)
    assert "Read timed out" in arxiv["diagnostics"][0]

    page = (ROOT / "scripts/offline_start.html").read_text(encoding="utf-8")
    case = page.split("names a timeout</dt>", 1)[1].split("</dd>", 1)[0]
    assert "<strong>The request timed out.</strong>" in case
    assert "In run 2" in case and "connect timeout=10" in case


def test_timeout_guide_matches_recordings():
    page = (ROOT / "scripts/offline_start.html").read_text(encoding="utf-8")
    guide = (ROOT / "docs/AGENT-INTEGRATION.md").read_text(encoding="utf-8")

    def source(recording, name):
        receipt = json.loads((RECORDINGS / f"{recording}.json").read_text(encoding="utf-8"))
        return next(row for row in receipt["sources"] if row["name"] == name)

    arxiv = source("Q2.serial", "arxiv")
    reason = re.search(r"<q>(.+?)</q>", page)[1]
    assert (arxiv["status"], arxiv["result_count"]) == ("failed", 0)
    assert reason in arxiv["diagnostics"][0] and reason in guide

    assert "/live-final/Q3.parallel.json" in page
    empty = {"name": "hn", "status": "completed", "result_count": 0, "diagnostics": []}
    assert source("Q3.parallel", "hn") == empty

    code = re.search(r"python3 -c '(.+?)'\n", guide)[1]
    assert f"python3 -c '{code}'" in page
    output = subprocess.run(
        [sys.executable, "-c", code], cwd=RECORDINGS, check=True, capture_output=True, timeout=15
    ).stdout.decode()
    lines = output.splitlines()
    assert len(lines) == 4 and all("'status': 'completed'" in line for line in lines[:3])
    assert reason in lines[3] and "'result_count': 0, 'status': 'failed'" in lines[3]


@pytest.mark.parametrize("occupied", [False, True])
def test_offline_build_requires_new_directory(tmp_path, occupied):
    sentinel = tmp_path / "existing"
    if occupied:
        sentinel.write_bytes(b"keep")
    with pytest.raises(subprocess.CalledProcessError):
        build("offline", tmp_path)
    assert list(tmp_path.iterdir()) == ([sentinel] if occupied else [])
    if occupied:
        assert sentinel.read_bytes() == b"keep"
