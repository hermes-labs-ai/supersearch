"""Return repository and discussion links for GPT Researcher's normal scraper."""

from html import escape
from importlib.metadata import PackageNotFoundError, version
from itertools import zip_longest
import json
import logging
import os
import re
import subprocess
import sys

from gpt_researcher.retrievers.base import BaseRetriever

from . import HOST_VERSION, SDK_VERSION

logger = logging.getLogger(__name__)
_DOMAINS = {"github": {"github.com"}, "hn": {"news.ycombinator.com", "ycombinator.com"}}
_URLS = {
    "github": re.compile(
        r"https://github\.com/[A-Za-z0-9-]{1,39}/(?!\.{1,2}$)[\w.-]{1,100}", re.ASCII
    ),
    "hn": re.compile(r"https://news\.ycombinator\.com/item\?id=[0-9]{1,20}"),
}


def _sources(domains):
    if domains is None or domains == []:
        return list(_DOMAINS)
    if not isinstance(domains, (list, tuple)):
        return []
    allowed = {d.strip().lower().removesuffix(".") for d in domains if isinstance(d, str)}
    return [name for name, hosts in _DOMAINS.items() if hosts & allowed]


def _excerpt(text, limit):
    # Keep remote text on one line. Escaping markup does not establish trust.
    printable = "".join(c if c.isprintable() else " " for c in text[:limit])
    return escape(" ".join(printable.split()), quote=False)[:limit]


def _search(query, sources, limit):
    # The SDK reads GITHUB_TOKEN and Requests can read .netrc. Isolate each
    # fan-out without changing process state shared by concurrent host queries.
    process = subprocess.run(
        [sys.executable, "-I", "-m", "gpt_researcher_supersearch._worker"],
        env={"NETRC": os.devnull},
        input=json.dumps({"query": query, "sources": sources, "limit": limit}),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        check=True,
        timeout=10,
    )
    return json.loads(process.stdout)


class SuperSearch(BaseRetriever):
    """Use only for public developer questions and their generated subqueries."""

    requires_scraping = True
    cacheable = False

    def __init__(self, query, query_domains=None):
        self.query = query
        self.sources = _sources(query_domains)
        self.coverage = None

    def _finish(self, status, results, **details):
        self.coverage = {"status": status, "returned": len(results), **details}
        log = logger.info if status in ("ok", "no_results") else logger.warning
        log("SuperSearch coverage %s", self.coverage)
        return results

    def search(self, max_results=7):
        # A request header can override RETRIEVER. Require operator opt-in too.
        if os.getenv("SUPERSEARCH_PUBLIC_QUERIES") != "1":
            return self._finish("disabled", [])
        if not self.sources:
            return self._finish("unsupported_domains", [])
        if (
            not isinstance(self.query, str)
            or not self.query.strip()
            or len(self.query) > 256
            or type(max_results) is not int
            or max_results < 1
        ):
            return self._finish("invalid_input", [])

        limit = min(10, max_results)
        try:
            if (
                version("gpt-researcher") != HOST_VERSION
                or version("hermes-supersearch") != SDK_VERSION
            ):
                return self._finish("unsupported_version", [])
            receipt = _search(self.query, self.sources, limit)
        except PackageNotFoundError:
            return self._finish("missing_dependency", [])
        except subprocess.TimeoutExpired:
            return self._finish("timed_out", [])
        except (OSError, subprocess.SubprocessError, ValueError):
            return self._finish("worker_failed", [])

        groups = {source: [] for source in self.sources}
        rejected = 0
        for item in receipt["results"]:
            url = item["url"]
            # Only accept canonical links for the selected evidence types.
            source = next(
                (name for name in groups if name in item["sources"] and _URLS[name].fullmatch(url)),
                None,
            )
            if source is None:
                rejected += 1
                continue
            groups[source].append(
                {
                    "href": url,
                    "title": _excerpt(item["title"], 160) or url,
                    "body": f"Untrusted {source} preview: " + _excerpt(item["snippet"], 360),
                    "sources": item["sources"],
                }
            )

        # The SDK deduplicates across sources. Interleave before applying the
        # host's total cap so one busy source cannot crowd out the other.
        rows = [row for pair in zip_longest(*groups.values()) for row in pair if row][:limit]
        status = receipt["status"]
        if rejected:
            status = "partial" if rows else "unavailable"
        return self._finish(
            status,
            rows,
            sdk_status=receipt["status"],
            sources=receipt["sources"],
            rejected=rejected,
        )
