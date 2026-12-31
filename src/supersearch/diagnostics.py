"""Thread-local runtime diagnostics for search and fetch operations."""

from __future__ import annotations

import re
import sys
import threading
from contextlib import contextmanager
from collections.abc import Iterator

from . import exit_guard

_STATE = threading.local()


@contextmanager
def capture_diagnostics() -> Iterator[list[str]]:
    """Capture diagnostics emitted in the current thread only."""
    messages: list[str] = []
    previous = getattr(_STATE, "sink", None)
    _STATE.sink = messages
    try:
        yield messages
    finally:
        if previous is None:
            delattr(_STATE, "sink")
        else:
            _STATE.sink = previous


def error_text(error: object) -> str:
    """Return the text of an error or message without the login from a URL."""
    text = re.sub(r"(?<=://)[^/?#\s]+@", "", str(error))
    # Some characters in a login make it look like a host or a port, which these messages quote.
    return re.sub(r"(?s)\b(Failed to parse|Invalid port): .*", r"\1", text)


def request_error(error: Exception) -> str:
    """Name a failed request to an address the user set, without quoting any of the address."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    return type(error).__name__ if status is None else f"HTTP {status}"


def report(message: str) -> None:
    """Record a diagnostic for status propagation and write it to stderr.

    A background thread writes nothing once Python is exiting, because a write that the
    shutdown cuts off can abort the process.
    """
    message = error_text(message)
    sink = getattr(_STATE, "sink", None)
    if sink is not None:
        sink.append(message)
    try:
        with exit_guard.hold():
            print(message, file=sys.stderr)
    except exit_guard.PythonIsExiting:
        pass
