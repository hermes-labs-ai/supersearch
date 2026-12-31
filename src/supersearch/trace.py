"""What one source did during one search, for its entry in the receipt.

``search_all`` opens a :class:`SourceTrace` on the source's thread. The source calls
``query_sent`` just before its request and ``cache_hit`` if it answers from disk. Web
sources also log each engine that ddgs asked. Without an open trace, all of this is a
no-op, so sources work the same when called directly.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import threading
from typing import Any

_STATE = threading.local()


class EngineLog:
    """HTTP statuses and result counts per web engine. Engines report from their own threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engines: dict[str, dict[str, Any]] = {}

    def _entry(self, name: str) -> dict[str, Any]:
        return self._engines.setdefault(
            name, {"statuses": [], "failure": None, "count": None, "asked": True, "seen": True}
        )

    def asked(self, name: str) -> None:
        with self._lock:
            self._entry(name)

    def not_asked(self, name: str) -> None:
        with self._lock:
            self._entry(name)["asked"] = False

    def not_seen(self, name: str) -> None:
        """This engine could not be watched, so nothing can be said about it."""
        with self._lock:
            self._entry(name)["seen"] = False

    def responded(self, name: str, status: object) -> None:
        if type(status) is int:
            with self._lock:
                self._entry(name)["statuses"].append(status)

    def failed(self, name: str, error: BaseException | str) -> None:
        with self._lock:
            self._entry(name)["failure"] = error if isinstance(error, str) else type(error).__name__

    def answered(self, name: str, count: int) -> None:
        with self._lock:
            self._entry(name)["count"] = count

    def rows(self) -> list[dict[str, Any]]:
        """One row per engine, by name, because ddgs shuffles its engines."""
        with self._lock:
            engines = {
                name: {**entry, "statuses": list(entry["statuses"])}
                for name, entry in sorted(self._engines.items())
            }
        rows = []
        for name, entry in engines.items():
            statuses, failure = entry["statuses"], entry["failure"]
            # An engine can send several requests. One that was turned away explains a miss.
            status = next((s for s in statuses if s != 200), statuses[-1] if statuses else None)
            if not entry["seen"]:
                outcome, status = "not_seen", None
            elif entry["count"]:
                outcome, status = "results", statuses[-1] if statuses else None
            elif not entry["asked"]:
                outcome = "not_asked"
            elif status not in (None, 200):
                outcome = "http_error"
            elif failure and "timeout" not in failure.lower():
                outcome = "error"
            elif failure or entry["count"] is None:
                outcome = "no_answer"
            else:
                outcome = "nothing_parsed"
            rows.append({
                "name": name,
                "outcome": outcome,
                "http_status": status,
                "result_count": entry["count"] or 0,
            })
        return rows

    def explain_short_results(self, *, silent: bool = False) -> list[str]:
        """Name the engines that may be why a web search has fewer results than requested.

        ``silent`` includes engines that never answered, if the caller has not named them.
        """
        rows = self.rows()
        notes = []
        for label, outcomes in (
            ("Some DDGS engines refused or failed", ("http_error", "error")),
            (
                "Some DDGS engines answered, but no results were read. Blocked or empty, cannot tell",
                ("nothing_parsed",),
            ),
            ("SuperSearch cannot see what some DDGS engines did", ("not_seen",)),
            ("DDGS got no answer from", ("no_answer",) if silent else ()),
        ):
            if named := [row for row in rows if row["outcome"] in outcomes]:
                details = [_describe(row) if row["outcome"] not in ("not_seen", "no_answer") else row["name"] for row in named]
                notes.append(f"{label}: {'; '.join(details)}")
        return notes

    def explain_no_results(self) -> str:
        """Say what is known about a web search without results, and what is not."""
        rows = self.rows()
        unclear = [row for row in rows if row["outcome"] in ("nothing_parsed", "not_seen")]
        if len(unclear) == len(rows):
            verdict = "blocked or empty, cannot tell"
        elif unclear:
            verdict = "some engines refused or failed. The rest: blocked or empty, cannot tell"
        else:
            verdict = "every engine refused or failed"
        details = "; ".join(_describe(row) for row in rows)
        return f"No web results: {verdict} ({details or 'no engine details available'})"


def _describe(row: dict[str, Any]) -> str:
    status = f"HTTP {row['http_status']}" if row["http_status"] else "HTTP status not seen"
    return row["name"] + " " + {
        "results": f"{row['result_count']} result(s)",
        "http_error": status,
        "nothing_parsed": f"{status}, no results parsed",
        "error": f"{status}, could not be read" if row["http_status"] else "failed",
        "no_answer": "no answer",
        "not_asked": "not asked",
        "not_seen": "(SuperSearch cannot see what it did)",
    }[row["outcome"]]


class SourceTrace:
    """The receipt fields a source fills in while it runs. Safe to read at any time."""

    def __init__(self) -> None:
        self.query_sent: str | None = None
        self.cached_at: float | None = None
        self.engines: EngineLog | None = None
        self.messages: list[str] = []

    def fields(self) -> dict[str, Any]:
        cached_at = self.cached_at
        fields: dict[str, Any] = {
            "query_sent": self.query_sent,
            "from_cache": cached_at is not None,
            "cached_at": None,
        }
        if cached_at is not None:
            moment = datetime.fromtimestamp(cached_at, timezone.utc)
            fields["cached_at"] = moment.isoformat().replace("+00:00", "Z")
        engines = self.engines.rows() if self.engines else []
        if engines:
            if all(row["outcome"] == "not_asked" for row in engines):
                fields["query_sent"] = None
            fields["engines"] = engines
        return fields


@contextmanager
def capture_trace(trace: SourceTrace | None = None) -> Iterator[SourceTrace]:
    """Collect what the source on this thread does, in ``trace`` if one is given."""
    previous = getattr(_STATE, "trace", None)
    _STATE.trace = trace = trace or SourceTrace()
    try:
        yield trace
    finally:
        _STATE.trace = previous


def query_sent(query: str | None) -> None:
    """Record the query text in the request this source is about to send, or None for no request."""
    if trace := getattr(_STATE, "trace", None):
        trace.query_sent = query


def cache_hit(cached_at: float) -> None:
    """Record that this source answered from a local entry written at ``cached_at``."""
    if trace := getattr(_STATE, "trace", None):
        trace.cached_at = cached_at


def service_messages(texts: list[str]) -> bool:
    """Keep what the service said next to its answer. False if there is no trace to keep it."""
    if trace := getattr(_STATE, "trace", None):
        trace.messages.extend(texts)
    return trace is not None


def engine_log() -> EngineLog:
    """Start the log for one web search and attach it to this source's trace."""
    log = EngineLog()
    if trace := getattr(_STATE, "trace", None):
        trace.engines = log
    return log
