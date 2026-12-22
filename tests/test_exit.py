"""Python must not shut down while a ddgs request is in flight. See ``exit_guard``.

Each test ends a real Python process and uses only stubs or a local socket. The probe is
registered before SuperSearch is imported, so it runs once SuperSearch has finished waiting
and sees what Python is about to shut down around. That shows the fault on every ddgs
release, including those whose HTTP client happens to survive it.
"""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading

import pytest

SRC = Path(__file__).parents[1] / "src"
PROBE = """
import atexit, json, os, sys, threading, time
seen = {"in_flight": 0, "answered": 0}

@atexit.register
def probe():
    seen["waited"] = time.monotonic() - ended
    print(json.dumps(seen), flush=True)

def tracked(ask):
    def wrapper(*args, **kwargs):
        seen["in_flight"] += 1
        try:
            result = ask(*args, **kwargs)
            seen["answered"] += 1
            return result
        finally:
            seen["in_flight"] -= 1
    return wrapper
"""
STUBS = """
from concurrent.futures import ThreadPoolExecutor
from supersearch.search import DuckDuckGoSearch

class OneEngine:
    "ddgs 9.0 asks its engine on the caller's thread."
    def __init__(self, seconds):
        self.ask = tracked(lambda query: time.sleep(seconds))
    def text(self, query, **options):
        return self.ask(query) or []

class ManyEngines(OneEngine):
    "ddgs 9.1 and later asks its engines on a pool."
    def _get_engines(self, category, backend):
        return [type("Engine", (), {"name": "stub", "search": staticmethod(self.ask)})()]
    def text(self, query, *, max_results, backend):
        with ThreadPoolExecutor() as pool:
            asked = [pool.submit(e.search, query) for e in self._get_engines("text", backend)]
            return [hit for future in asked for hit in future.result() or []]

def search(ddgs, seconds):
    searcher = DuckDuckGoSearch(use_cache=False)
    searcher.ddgs = ddgs
    return searcher.search("topic", deadline=time.monotonic() + seconds)

def press_ctrl_c(times):
    "Works even where the test run itself ignores SIGINT, as a background job does."
    import signal
    def interrupted(*args):
        seen["interrupts"] = seen.get("interrupts", 0) + 1
        raise KeyboardInterrupt
    signal.signal(signal.SIGINT, interrupted)
    def press():
        for _ in range(times):
            time.sleep(0.2)
            os.kill(os.getpid(), signal.SIGINT)
    return threading.Thread(target=press, daemon=True)
"""


def _end_a_process(script, *args):
    process = subprocess.run(
        [sys.executable, "-c", PROBE + script + "\nended = time.monotonic()", *map(str, args)],
        env=os.environ | {"PYTHONPATH": str(SRC)}, capture_output=True, text=True, timeout=30,
    )
    assert process.returncode == 0, process.stderr
    return json.loads(process.stdout.splitlines()[-1]), process.stderr


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A local HTTP server that stays silent until its event is set."""
    monkeypatch.setenv("SUPERSEARCH_CACHE_DIR", str(tmp_path / "cache"))
    listener = socket.create_server(("127.0.0.1", 0))
    answer = threading.Event()
    # Stop and join the accepting thread before releasing its file descriptor.
    listener.settimeout(0.1)

    def serve(connection):
        with connection:
            if answer.wait(30):
                try:
                    connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
                except OSError:
                    pass

    def accept():
        while not answer.is_set():
            try:
                connection = listener.accept()[0]
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=serve, args=(connection,), daemon=True).start()

    accepting = threading.Thread(target=accept, daemon=True)
    accepting.start()
    try:
        yield listener.getsockname()[1], answer
    finally:
        answer.set()
        accepting.join(timeout=2)
        listener.close()
        assert not accepting.is_alive()


# The installed ddgs with its own HTTP client. Every request goes to the local server.
REAL_CLIENT = """
# Load DDGS's lazy engine registry before starting the request budget.
# This test needs a live request at shutdown, even on a cold Python install.
import ddgs.ddgs
import supersearch.search
from supersearch import fanout_search
try:
    from ddgs.http_client import HttpClient as owner
    name = "request"
except ImportError:  # ddgs 9.0.0
    from ddgs import DDGS as owner
    name = "_get_url"
port, exiting, grace = sys.argv[1:]
owners = [owner]
try:  # Some releases have a second client.
    from ddgs.http_client2 import HttpClient2
    owners.append(HttpClient2)
except ImportError:
    pass
url = f"http://127.0.0.1:{port}/"
for owner in owners:
    original = getattr(owner, name)
    local = lambda self, *args, original=original, **options: original(self, "GET", url)
    setattr(owner, name, tracked(local))
supersearch.search.REQUEST_GRACE = float(grace)
# Give slow CI workers time to dispatch. Keep the same request grace and
# shutdown assertions, well below the socket's ten-second timeout.
receipt = fanout_search("topic", sources=["ddg"], deadline_seconds=3)
status = receipt["sources"][0]["status"]
assert status == "timed_out" and seen["in_flight"], (status, seen["in_flight"])
atexit.register(lambda: open(exiting, "w").close())  # Registered last, so it runs first.
"""


def test_exit_waits_for_the_real_client_but_not_for_its_socket_timeout(server, tmp_path):
    seen, _ = _end_a_process(REAL_CLIENT, server[0], tmp_path / "exiting", 0.1)

    assert seen["in_flight"] == 0
    assert seen["waited"] < 5  # The socket timeout is 10 s. Requests end with the 3 s deadline.


def test_an_answer_that_lands_during_exit_is_received_before_shutdown(server, tmp_path):
    port, answer = server
    exiting = tmp_path / "exiting"

    def answer_once_exit_begins():
        while not exiting.exists() and not answer.wait(0.001):
            pass
        answer.set()

    threading.Thread(target=answer_once_exit_begins, daemon=True).start()
    seen, _ = _end_a_process(REAL_CLIENT, port, exiting, 5)  # Requests stay open to receive it.

    assert seen["in_flight"] == 0 and seen["answered"]


@pytest.mark.parametrize("ddgs", ["OneEngine", "ManyEngines"])
def test_exit_waits_when_a_daemon_thread_of_the_host_is_searching(ddgs):
    seen, _ = _end_a_process(STUBS + f"""
threading.Thread(target=search, args=({ddgs}(0.6), 5), daemon=True).start()
while not seen["in_flight"]: time.sleep(0.01)
""")

    assert (seen["in_flight"], seen["answered"]) == (0, 1)


def test_exit_waits_until_an_engine_thread_has_ended_and_let_go_of_its_client():
    seen, _ = _end_a_process(STUBS + """
class Client:
    "Stands for native code that still has work to do when it is freed."
    __del__ = tracked(lambda self: time.sleep(0.4))
def use(client):
    seen["used"] = True
from supersearch import exit_guard
exit_guard.start(threading.Thread(target=use, args=(Client(),), daemon=True))
""")

    assert (seen["used"], seen["in_flight"], seen["answered"]) == (True, 0, 1)


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX signals")
def test_exit_waits_for_a_request_that_has_no_thread_of_its_own():
    # The request then runs on ddgs's pool. Python waits for that pool, until Ctrl-C.
    seen, stderr = _end_a_process(STUBS + """
start = threading.Thread.start
def refuse(thread):
    if thread.name.startswith("supersearch-ddgs-"):
        raise RuntimeError("can't start new thread")
    start(thread)
threading.Thread.start = refuse

class SharedPool(ManyEngines):
    "ddgs 9.4 to 9.11 can return while its pool is still busy."
    pool = ThreadPoolExecutor()
    def text(self, query, *, max_results, backend):
        for engine in self._get_engines("text", backend):
            self.pool.submit(engine.search, query)
        while not seen["in_flight"]: time.sleep(0.01)
        return [{"title": "", "href": "https://example.org/", "body": ""}] * max_results

assert search(SharedPool(1.5), 5)
press_ctrl_c(2).start()
""")

    assert "KeyboardInterrupt" in stderr
    assert (seen["interrupts"], seen["in_flight"], seen["answered"]) == (2, 0, 1)


@pytest.mark.parametrize("ddgs", ["OneEngine", "ManyEngines"])
def test_no_background_request_starts_once_exit_has_stopped_waiting(ddgs):
    seen, stderr = _end_a_process(f"""
stopped_waiting, searched = threading.Event(), threading.Event()
def search_too_late():
    from supersearch.diagnostics import capture_diagnostics
    stopped_waiting.wait()
    with capture_diagnostics() as notes:
        seen["urls"] = search({ddgs}(0), 5)
    seen["notes"] = notes
    searched.set()

@atexit.register
def let_it_search():
    stopped_waiting.set()
    searched.wait(5)
""" + STUBS + "threading.Thread(target=search_too_late, daemon=True).start()")

    assert (seen["answered"], seen["urls"]) == (0, [])
    assert seen["notes"] == ["Error searching: Python is exiting"]
    assert stderr == "", "a background thread wrote to stderr as Python shut down"


def test_an_exit_hook_of_the_host_can_still_search_with_ddgs_90():
    seen, _ = _end_a_process("""
atexit.register(lambda: search(OneEngine(0), 5))
""" + STUBS)

    assert seen["answered"] == 1


def test_exit_waits_until_a_diagnostic_is_written():
    seen, _ = _end_a_process(STUBS + """
from supersearch.diagnostics import report
class SlowStderr:
    def __init__(self):
        self.write = tracked(lambda text: time.sleep(0.3))
    def flush(self):
        pass
sys.stderr = SlowStderr()
threading.Thread(target=report, args=("note",), daemon=True).start()
while not seen["in_flight"]: time.sleep(0.01)
""")

    assert (seen["in_flight"], seen["answered"]) == (0, 2)  # The text, then the line end.


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX signals")
def test_ctrl_c_does_not_cut_the_wait_short():
    seen, _ = _end_a_process(STUBS + """
search(ManyEngines(1.5), 0.2)
atexit.register(press_ctrl_c(3).start)
""")

    assert (seen["interrupts"], seen["in_flight"], seen["answered"]) == (3, 0, 1)


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX signals")
def test_a_signal_handler_that_exits_does_not_cut_the_wait_short():
    # Many services turn SIGTERM into sys.exit(). Here the search returns early with enough
    # hits, and one engine stays silent until the signal has been handled.
    seen, _ = _end_a_process(STUBS + """
import signal
from supersearch import exit_guard
handled = threading.Event()

class OneSilent(ManyEngines):
    def __init__(self):
        self.ask = tracked(lambda query: handled.wait(10) and time.sleep(0.3))
    def _get_engines(self, category, backend):
        hits = [{"title": "", "href": f"https://example.org/{n}", "body": ""} for n in range(3)]
        good = type("Engine", (), {"name": "good", "search": staticmethod(lambda query: hits)})()
        return [*super()._get_engines(category, backend), good]

def stop(*args):
    handled.set()
    sys.exit()
signal.signal(signal.SIGTERM, stop)

def terminate():
    while not exit_guard._exiting: time.sleep(0.01)
    seen["at_signal"] = seen["in_flight"]
    os.kill(os.getpid(), signal.SIGTERM)

seen["hits"] = len(search(OneSilent(), 2))
threading.Thread(target=terminate, daemon=True).start()
""")

    assert (seen["hits"], seen["at_signal"]) == (3, 1)
    assert (seen["in_flight"], seen["answered"]) == (0, 1)


def test_exit_does_not_wait_for_a_search_that_ctrl_c_ended_on_the_main_thread():
    seen, _ = _end_a_process(STUBS + """
from supersearch import exit_guard
class Interrupted(set):
    "Ctrl-C can arrive before the main thread is taken off the list."
    def discard(self, thread):
        raise KeyboardInterrupt
exit_guard._holders = Interrupted()
try:
    search(OneEngine(0), 5)
except KeyboardInterrupt:
    seen["listed"] = len(exit_guard._holders)
""")

    assert (seen["listed"], seen["in_flight"]) == (1, 0)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
def test_a_forked_child_does_not_wait_for_its_parents_requests():
    seen, _ = _end_a_process(STUBS + """
import warnings
warnings.simplefilter("ignore")
threading.Thread(target=search, args=(OneEngine(3), 5), daemon=True).start()
while not seen["in_flight"]: time.sleep(0.01)
child = os.fork()
if not child:
    atexit.unregister(probe)
    sys.exit(0)
forked = time.monotonic()
assert os.waitpid(child, 0)[1] == 0
seen["child"] = time.monotonic() - forked
""")

    assert seen["child"] < 2
    assert seen["in_flight"] == 0
