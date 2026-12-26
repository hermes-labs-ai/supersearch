"""Make Python's exit wait for background work that is not safe to cut off.

Python does not wait for daemon threads when it exits. Two things they do can then abort the
whole process: coming back from ddgs's HTTP client, which is native code, and writing to
stderr. So SuperSearch does both under this guard. When Python begins to exit, the guard
lets no other thread start such work, then waits for what is under way. ``web_search``
limits that wait by ending its requests just after the caller's deadline.
"""

import atexit
from collections.abc import Iterator
from contextlib import contextmanager
import os
import threading
import time

_lock = threading.RLock()
_holders: set[threading.Thread] = set()  # Inside ``hold``. Waited for until they leave it.
_started: set[threading.Thread] = set()  # From ``start``. Waited for until they have ended.
_exiting: threading.Thread | None = None  # The thread that is ending Python, once it is.


class PythonIsExiting(RuntimeError):
    """It is too late to start this work."""


def check() -> None:
    """Raise ``PythonIsExiting`` if Python may shut down while this thread is still running."""
    if _exiting not in (None, threading.current_thread()):
        raise PythonIsExiting("Python is exiting")


@contextmanager
def hold() -> Iterator[None]:
    """Keep Python from shutting down while the current thread is in this block."""
    thread = threading.current_thread()
    with _lock:
        check()
        entered = thread not in _holders
        _holders.add(thread)
    try:
        yield
    finally:
        if entered:
            with _lock:
                _holders.discard(thread)


def start(thread: threading.Thread) -> None:
    """Start a thread and keep Python from shutting down until it has ended."""
    with _lock:
        if _exiting:
            raise PythonIsExiting("Python is exiting")
        thread.start()
        _started.difference_update([old for old in _started if not old.is_alive()])
        _started.add(thread)


@atexit.register
def _wait() -> None:
    # Python calls this while everything still works, before it starts to shut down.
    global _exiting
    while True:
        try:
            with _lock:
                _exiting = threading.current_thread()
                # ``is_alive`` alone would not do. Before Python 3.13, a ``join`` cut short by
                # Ctrl-C marks a thread as ended while it still runs. The exiting thread can
                # itself be a holder if Ctrl-C ended its search.
                if _holders <= {_exiting} and not any(t.is_alive() for t in _started):
                    return
            time.sleep(0.01)
        except BaseException:  # Ctrl-C or a handler's sys.exit() must not end the wait.
            pass


def _reset() -> None:
    global _lock
    _lock = threading.RLock()
    _holders.clear()
    _started.clear()


if hasattr(os, "register_at_fork"):  # A forked child has none of its parent's other threads.
    os.register_at_fork(after_in_child=_reset)
