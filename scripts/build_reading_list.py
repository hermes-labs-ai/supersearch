"""Build the offline Node command from the reviewed browser logic and CLI adapter."""

import argparse
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = b"// @include comparison"


def comparison_script(html: bytes) -> bytes:
    start = b'<script id="comparison">'
    if html.count(start) != 1:
        raise ValueError("Expected one comparison script")
    body, closing, _ = html.partition(start)[2].partition(b"</script>")
    if not closing or not body.strip():
        raise ValueError("Missing comparison script")
    return body


def build(destination: Path) -> None:
    body = comparison_script((ROOT / "public-demo/compare.html").read_bytes())
    adapter = (ROOT / "scripts/reading_list_cli.mjs").read_bytes()
    if adapter.count(MARKER) != 1:
        raise ValueError("Expected one insertion point")
    license_text = (ROOT / "LICENSE").read_bytes()
    license_lines = b"".join(b"// " + line + b"\n" for line in license_text.splitlines())
    content = adapter.replace(MARKER, body) + b"\n" + license_lines

    destination.mkdir(parents=True, exist_ok=True)
    command = destination / "reading-list.mjs"
    checksum = destination / "reading-list.mjs.sha256"
    if checksum.exists() or checksum.is_symlink():
        raise FileExistsError(checksum)
    with command.open("xb") as stream:
        stream.write(content)
    digest = hashlib.sha256(content).hexdigest()
    with checksum.open("xb") as stream:
        stream.write(f"{digest}  {command.name}\n".encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    build(parser.parse_args().destination)
