"""Build the offline comparison download using only the Python standard library."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def build(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / "compare.pyz"
    checksum = destination / "compare.pyz.sha256"
    if checksum.exists():
        raise FileExistsError(checksum)
    # Only reviewed sources, never the package initializer or live adapters.
    members = {
        "__main__.py": (ROOT / "examples/compare_receipts.py").read_bytes(),
        "supersearch/__init__.py": b"",
        "supersearch/receipt_coverage.py": (ROOT / "src/supersearch/receipt_coverage.py").read_bytes(),
        "LICENSE": (ROOT / "LICENSE").read_bytes(),
    }
    with ZipFile(archive, "x") as bundle:
        for name, content in members.items():
            # Store exact bytes with fixed timestamps and Unix permissions.
            info = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, content)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    with checksum.open("xb") as stream:
        stream.write(f"{digest}  {archive.name}\n".encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    build(parser.parse_args().destination)
