"""Check the portable reading-list build without requiring Node.js."""

from hashlib import sha256
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "public-demo/compare.html"
NAME = "reading-list.mjs"
pytestmark = pytest.mark.skipif(not PAGE.is_file(), reason="Pages demo excluded from the sdist")


def build(directory):
    subprocess.run(
        [sys.executable, "-I", "-S", ROOT / "scripts/build_reading_list.py", directory],
        cwd=directory.parent,
        check=True,
        timeout=15,
    )
    data = (directory / NAME).read_bytes()
    checksum = (directory / f"{NAME}.sha256").read_bytes()
    assert checksum == f"{sha256(data).hexdigest()}  {NAME}\n".encode("ascii")
    return data


def test_reproducible_reading_list_matches_browser_and_guide(tmp_path):
    data = build(tmp_path / "first")
    second = tmp_path / "second"
    second.mkdir()
    assert data == build(second)

    page = PAGE.read_bytes()
    _, scripts = page.split(b'<script id="comparison">')
    body, end, _ = scripts.partition(b"</script>")
    assert end and body.strip()
    assert data.count(body) == 1

    guide = (ROOT / "docs/AGENT-INTEGRATION.md").read_text(encoding="utf-8")
    digest = sha256(data).hexdigest()
    checks = guide.split("```")[1::2]
    assert any(NAME in block and f'digest !== "{digest}"' in block for block in checks)


@pytest.mark.parametrize("existing", [NAME, f"{NAME}.sha256"])
def test_reading_list_build_preserves_existing_file(tmp_path, existing):
    path = tmp_path / existing
    path.write_bytes(b"previous download")
    with pytest.raises(subprocess.CalledProcessError):
        build(tmp_path)
    assert path.read_bytes() == b"previous download"
    assert list(tmp_path.iterdir()) == [path]
