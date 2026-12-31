"""SuperSearch - deadline-bounded search fan-out for agents and engineers."""

__version__ = "0.13.2+dev"
__author__ = "Hermes Labs"

from .batch import batch_search
from .search import DuckDuckGoSearch, SearchResult
from .product import search as fanout_search
from .sources import (
    HackerNewsSearch,
    GitHubSearch,
    ArxivSearch,
    SemanticScholarSearch,
    SearXNGSearch,
    search_all,
)

__all__ = [
    "DuckDuckGoSearch",
    "SearchResult",
    "fanout_search",
    "screen_receipt",
    "screened_search",
    "batch_search",
    "HackerNewsSearch",
    "GitHubSearch",
    "ArxivSearch",
    "SemanticScholarSearch",
    "SearXNGSearch",
    "search_all",
]


def __getattr__(name: str):
    """Keep optional features out of the default import path."""

    if name in {"screen_receipt", "screened_search"}:
        from . import screening

        return getattr(screening, name)

    if name == "LocalReranker":
        from .rerank import LocalReranker

        return LocalReranker
    raise AttributeError(name)
