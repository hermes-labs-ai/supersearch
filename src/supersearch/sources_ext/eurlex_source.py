"""EUR-Lex, the official collection of EU law. It cannot be searched today."""

import re

import requests
from lxml import html as _lxml_html

from ..diagnostics import report
from ..search import SearchResult

DOCUMENT_URL = "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:"

KNOWN_LAWS = {
    "AI Act": ("32024R1689", "Regulation 2024/1689 on Artificial Intelligence"),
    "GDPR": ("32016R0679", "Regulation 2016/679 on Data Protection (GDPR)"),
    "NIS Directive": ("32022L2555", "Directive 2022/2555 (NIS2)"),
    "Digital Services": ("32022R2065", "Digital Services Act 2022/2065"),
    "DORA": ("32022R2554", "Digital Operational Resilience Act"),
}


class EurLexSource:
    """Links to five well-known EU laws, and fetches documents. It does not search."""

    unavailable = (
        "SuperSearch's EUR-Lex query found nothing even for 'regulation' on 2026-12-31, so it does "
        "not work. Nothing was sent. Search at https://eur-lex.europa.eu/ instead."
    )

    def __init__(self, timeout: int = 10):
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (compatible; SuperSearch/1.0)"
        })

    def search(self, query: str, max_results: int = 10) -> list[SearchResult]:
        raise RuntimeError(self.unavailable)

    @staticmethod
    def built_in(query: str, max_results: int) -> list[SearchResult]:
        """The well-known laws that the query names. Each result says that it was not searched for."""
        return [
            SearchResult(
                title=title,
                url=DOCUMENT_URL + number,
                snippet=f"Built-in list, not a search result. EU law known as {name}.",
            )
            for name, (number, title) in KNOWN_LAWS.items()
            if re.search(rf"\b{re.escape(name)}\b", query, re.IGNORECASE)
        ][:max_results]

    def fetch(self, url: str) -> str:
        """
        Fetch the text content of a EUR-Lex document.

        Strips navigation, metadata, and returns clean article text.

        Args:
            url: EUR-Lex document URL

        Returns:
            Clean text content of the document
        """
        try:
            resp = self.session.get(url, timeout=self.timeout)
            resp.raise_for_status()

            tree = _lxml_html.fromstring(resp.text)

            # Strip noise elements in place.
            for tag in tree.xpath("//script|//style|//nav|//header|//footer"):
                parent = tag.getparent()
                if parent is not None:
                    parent.remove(tag)

            # Try EUR-Lex content containers (XPath equivalents of the CSS selectors).
            content = None
            for xpath in [
                "//div[contains(@class, 'oj-doc-body')]",
                "//div[@id='document-body']",
                "//div[contains(@class, 'DocIntro')]",
                "//article[contains(@class, 'document')]",
                "//div[@role='main']",
            ]:
                nodes = tree.xpath(xpath)
                if nodes:
                    content = nodes[0]
                    break

            if content is None:
                body = tree.xpath("//body")
                content = body[0] if body else None

            if content is not None:
                text = "\n".join(
                    t.strip()
                    for t in content.itertext()
                    if t and t.strip()
                )
                text = re.sub(r"\n\s*\n+", "\n\n", text)
                return text.strip()

            return ""

        except Exception as e:
            report(f"Error fetching document: {e}")
            return ""
