"""Check the offline kit against the recorded searches and standalone tools."""

from hashlib import sha256
from pathlib import Path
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
