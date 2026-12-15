"""Check the published comparison against the receipts shipped in this repository."""

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from supersearch.receipt_coverage import project_coverage

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "public-demo/index.html"


@pytest.mark.skipif(not PAGE.is_file(), reason="Pages demo excluded from the sdist")
def test_sqlite_comparison():
    page = PAGE.read_text(encoding="utf-8")
    start = page.rindex("<section", 0, page.index('id="compare"'))
    section = ET.fromstring(page[start : page.index("</section>", start) + len("</section>")])
    assert "https://hermes-labs-ai.github.io/supersearch/#compare" in (ROOT / "README.md").read_text(
        encoding="utf-8"
    )

    headers = section.findall(".//thead//a")
    rows = [[cell.text for cell in row.findall("td")] for row in section.findall(".//tbody/tr")]
    receipts = []
    for i, mode in enumerate(("serial", "parallel")):
        path = f"product_evaluation/results/live-final/Q2.{mode}.json"
        assert headers[i].get("href") == (
            f"https://raw.githubusercontent.com/hermes-labs-ai/supersearch/v0.13.0/{path}"
        )
        receipt = json.loads((ROOT / path).read_text(encoding="utf-8"))
        receipts.append(receipt)
        assert receipt["execution"]["mode"] == mode
        assert receipt["retrieved_at"].startswith("2026-07-18")
        summary = project_coverage(receipt)
        arxiv = next(s for s in summary["sources"] if s["name"] == "arxiv")
        cell = "Failed" if arxiv["status"] == "failed" else f"{arxiv['result_count']} papers"
        assert [row[i] for row in rows] == [summary["status"], str(summary["result_count"]), cell]

    serial, parallel = receipts
    assert serial["query"] == parallel["query"]
    assert serial["execution"]["deadline_enforced"] is False
    assert parallel["execution"]["deadline_enforced"] is True
    assert parallel["execution"]["deadline_seconds"] == 12
    common = [(r["url"], r["sources"]) for r in serial["results"]]
    assert len(common) == 9
    assert common == [(r["url"], r["sources"]) for r in parallel["results"][:9]]

    papers = parallel["results"][9:]
    assert len(papers) == 3 and all(r["sources"] == ["arxiv"] for r in papers)
    listing = section.find(".//ol")
    first = int(listing.get("start"))
    links = [(i, a.text, a.get("href")) for i, a in enumerate(listing.findall("li/a"), first)]
    assert links == [(r["rank"], r["title"], r["url"]) for r in papers]
    assert "coarse structure" in papers[-1]["snippet"]
