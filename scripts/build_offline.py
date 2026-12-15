"""Build the self-contained SuperSearch replay and the matching Pages downloads."""

import argparse
import hashlib
from pathlib import Path
import re
import runpy
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
NAME = "supersearch-offline"


def checksum(name: str, data: bytes) -> bytes:
    return f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode("ascii")


def start_page(script: bytes, files: dict[str, bytes]) -> bytes:
    template = (ROOT / "scripts/offline_start.html").read_bytes()
    parts = {b"@@COMPARISON@@": script}
    # Script data is parsed as raw text. A literal closing tag in a search
    # result must never terminate the JSON block. Substitute in one pass.
    for mode in ("parallel", "serial"):
        key = f"@@{mode.upper()}@@".encode("ascii")
        parts[key] = files[f"Q2.{mode}.json"].replace(b"<", b"\\u003c")
    if any(template.count(marker) != 1 for marker in parts):
        raise ValueError("Expected one insertion point per replay input")
    return re.sub(b"|".join(parts), lambda match: parts[match[0]], template)


def build(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    # Invoke the same builders as standalone downloads even under python -I -S.
    node = runpy.run_path(str(ROOT / "scripts/build_reading_list.py"))
    node["build"](destination)
    runpy.run_path(str(ROOT / "scripts/build_compare.py"))["build"](destination)
    files = {
        "compare.html": (ROOT / "public-demo/compare.html").read_bytes(),
        **{
            name: (ROOT / "product_evaluation/results/live-final" / name).read_bytes()
            for name in ("Q2.parallel.json", "Q2.serial.json")
        },
    }
    files["START.html"] = start_page(
        node["comparison_script"](files["compare.html"]), files
    )
    for name, data in files.items():
        with (destination / name).open("xb") as stream:
            stream.write(data)
    for name in ("compare.pyz", "reading-list.mjs"):
        files[name] = (destination / name).read_bytes()
        files[name + ".sha256"] = (destination / (name + ".sha256")).read_bytes()
    files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    files["SHA256SUMS"] = b"".join(
        checksum(name, files[name]) for name in sorted(files)
    )

    archive = destination / f"{NAME}.zip"
    with ZipFile(archive, "x") as bundle:
        for name, data in sorted(files.items()):
            info = ZipInfo(f"{NAME}/{name}", (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, data)
    with (destination / f"{archive.name}.sha256").open("xb") as stream:
        stream.write(checksum(archive.name, archive.read_bytes()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    build(parser.parse_args().destination)
