"""Drive ``supersearch mcp`` with the SDK's own client over stdio. No test uses the network."""

import json
from pathlib import Path
import signal
import subprocess
import sys
import time

import anyio
from jsonschema import Draft202012Validator
from mcp import Client, MCPError, StdioServerParameters, stdio_client
import pytest

from supersearch import __main__ as cli
from supersearch import fanout_search, mcp_server, product

ROOT = Path(__file__).resolve().parent.parent
# The stub server has no unavailable sources, so it offers all but the self-hosted one.
OFFERED = [name for name in product.available_sources() if name != "searxng"]
SCHEMA = json.loads((ROOT / "docs/search-receipt-v1.schema.json").read_text())

# The real command, with sockets denied and stub sources. The query says how each one behaves.
SERVER = """
import socket, sys, time
sys.path.insert(0, sys.argv.pop(1))
def denied(*args, **kwargs): raise AssertionError("network used")
socket.socket.connect = socket.create_connection = socket.getaddrinfo = denied
import primp  # The client of ddgs is native code, which the line above does not stop.
primp.Client = denied
from supersearch import product, sources
from supersearch.__main__ import main
from supersearch.diagnostics import report
from supersearch.search import SearchResult
def stub(name):
    class Stub:
        def search(self, query, max_results=3):
            print("stray print from", name)
            if f"{name}:fail" in query:
                report("HTTP 503")
                return []
            if f"{name}:slow" in query:
                time.sleep(30)
            if "flood" in query:
                for i in range(400):
                    report(f"{name} problem {i} " + "x" * 80)
            if "web" in query and name == "ddg":
                return RealWebSearch().search(query, max_results)
            if "pause" in query:
                time.sleep(1)
            if "nothing" in query:
                return []
            text = "word " * 1000 if "long" in query else "snippet \\ud800"
            return [SearchResult(f"{name} {i} {query}", f"https://{name}.example/{i}", text,
                                 sources=[name]) for i in range(max_results)]
    return Stub
from supersearch.search import DuckDuckGoSearch
class FakeDdgs:
    def text(self, query, **options):
        return [{"title": "T", "href": "https://e.example/", "body": ""}]
class RealWebSearch(DuckDuckGoSearch):
    def __init__(self):
        self.ddgs, self.backend, self.use_cache, self.cache_ttl = FakeDdgs(), "auto", True, 86400
stubs = {name: stub(name) for name in sources._source_map()}
product._source_map = sources._source_map = lambda: stubs
if "no-watcher" in sys.argv:
    sys.argv.remove("no-watcher")
    from supersearch import mcp_server
    mcp_server._watch_stdout = lambda: None
if "crash" in sys.argv:
    sys.argv.remove("crash")
    def search(*args, **kwargs): raise RuntimeError("secret detail")
    product.search = search
main()
"""


def command(*extra):
    return [sys.executable, "-c", SERVER, str(ROOT / "src"), "mcp", *extra]


def with_client(scenario, *extra):
    async def run():
        program, *args = command(*extra)
        server = stdio_client(StdioServerParameters(command=program, args=args))
        async with Client(server) as client:
            return await scenario(client)

    return anyio.run(run)


def call(*extra, **arguments):
    return with_client(lambda c: c.call_tool(mcp_server.TOOL_NAME, arguments), *extra)


def receipt_of(result):
    receipt = json.loads(result.content[0].text)
    assert receipt == result.structured_content
    return receipt


def test_lists_one_read_only_open_world_tool():
    [tool] = with_client(lambda client: client.list_tools()).tools
    assert tool.name == "search_public_sources"
    assert tool.annotations.read_only_hint is True
    assert tool.annotations.open_world_hint is True
    Draft202012Validator.check_schema(tool.input_schema)
    properties = tool.input_schema["properties"]
    assert properties["sources"]["items"]["enum"] == [*OFFERED, "web"]
    for word in (*SCHEMA["properties"]["status"]["enum"], "degraded", "query_sent", "from_cache"):
        assert f"`{word}`" in tool.description
    assert len(tool.description) < 2048  # Claude Code cuts longer ones off.


def test_returns_the_receipt_as_it_is():
    result = call(query="sqlite")
    receipt = receipt_of(result)
    Draft202012Validator(SCHEMA).validate(receipt)
    assert not result.is_error
    assert receipt["status"] == "ok"
    assert [s["name"] for s in receipt["sources"]] == list(product.DEFAULT_SOURCES)
    assert receipt["result_count"] == len(receipt["results"]) == 12
    assert receipt["results"][0]["snippet"] == "snippet ?"  # Half a surrogate pair.


def _receipt(sources=("ddg",), results=1, diagnostics=(), snippet="s", url="https://e.example/", **leg):
    legs = [{"name": name, "status": "degraded", "result_count": results,
             "diagnostics": list(diagnostics), "query_sent": "q", **leg} for name in sources]
    rows = [{"rank": 0, "title": "t", "url": f"{url}{name}/{i}", "snippet": snippet,
             "sources": [name], "score": None} for name in sources for i in range(results)]
    return {"schema_version": "supersearch.search.v1", "query": "q", "status": "partial",
            "sources": legs, "result_count": len(rows), "results": rows}


def _size(receipt):
    return len(json.dumps(receipt, ensure_ascii=False, separators=(",", ":")))


def test_many_diagnostics_do_not_push_out_the_results():
    short = mcp_server.fit(_receipt(results=10, diagnostics=[f"problem {i} " + "x" * 90 for i in range(400)]))
    assert _size(short) <= mcp_server.MAX_RESPONSE_CHARS
    assert len(short["results"]) == 10
    said = short["sources"][0]["diagnostics"]
    assert len(said) == 4 and said[-1].startswith("397 more")
    assert said[2].startswith("problem 399")  # The last one sums up a web search.


def test_the_sources_of_left_out_results_are_named():
    short = mcp_server.fit(_receipt(("ddg", "hn", "github"), results=40, snippet="s" * 900))
    left_out = {name: 40 - sum(name in r["sources"] for r in short["results"])
                for name in ("ddg", "hn", "github")}
    assert all(left_out.values())
    for name, count in left_out.items():
        assert f"{name} ({count})" in short["response_note"]


def test_the_recorded_query_is_never_shortened():
    sent = "SELECT " + "x" * 1223
    receipt = _receipt(("ddg", "eurlex"), results=40, snippet="s" * 900, query_sent=sent)
    receipt["query"] = "y" * 700
    short = mcp_server.fit(receipt)
    assert "response_note" in short
    assert short["query"] == receipt["query"]
    assert [s["query_sent"] for s in short["sources"]] == [sent, sent]


@pytest.mark.parametrize("receipt, kept", [
    (_receipt(snippet="s" * 90_000), 1),  # The only result, and too long as it is.
    (_receipt(url="https://e.example/" + "u" * 40_000), 0),
    (_receipt(tuple(product.available_sources()), diagnostics=["d" * 5000] * 50,
              query_sent='"' * 700, engines=[{"name": "e" * 50}] * 40), 1),
    (_receipt(new=["n" * 400] * 200), 1),  # A field this version does not know.
    (_receipt(query_sent="q" * 60_000), 1),
])
def test_the_size_limit_always_holds(receipt, kept):
    short = mcp_server.fit(receipt)
    assert _size(short) <= mcp_server.MAX_RESPONSE_CHARS
    assert (len(short["results"]) > 0) == bool(kept)
    assert ("No result fits" in short["response_note"]) == (not kept)
    assert [s["name"] for s in short["sources"]] == [s["name"] for s in receipt["sources"]]
    assert all(s.get("query_sent", receipt["sources"][0]["query_sent"])
               == receipt["sources"][0]["query_sent"] for s in short["sources"])


def test_a_flood_of_diagnostics_reaches_the_client_within_the_limit():
    result = call(query="flood", max_per_source=10)
    assert len(result.content[0].text) <= mcp_server.MAX_RESPONSE_CHARS
    assert receipt_of(result)["results"]


@pytest.mark.parametrize("extra, saved", [((), False), (("--cache",), True)])
def test_searches_are_saved_only_on_request(monkeypatch, tmp_path, extra, saved):
    # The SDK's client hands on only a few variables, so set the folder in the server.
    async def scenario(client):
        [tool] = (await client.list_tools()).tools
        replies = [await client.call_tool(mcp_server.TOOL_NAME, {"query": "web", "sources": ["ddg"]})
                   for _ in range(2)]
        return tool, [receipt_of(reply) for reply in replies]

    monkeypatch.setattr(sys.modules[__name__], "SERVER", SERVER.replace(
        "import socket,", f"import os; os.environ['SUPERSEARCH_CACHE_DIR'] = {str(tmp_path)!r}\nimport socket,", 1))
    tool, (first, second) = with_client(scenario, *extra)
    assert bool(list(tmp_path.iterdir())) == saved
    assert second["sources"][0]["from_cache"] == saved
    assert tool.annotations.read_only_hint == (not saved)
    assert ("saved on this computer" in tool.description) == saved
    assert first["cache"]["ddgs_ttl_seconds"] == (86400 if saved else 0)


def test_unknown_receipt_fields_pass_through():
    receipt = {"new": {"field": [1]}, "sources": [{"query_sent": "q"}], "results": []}
    assert mcp_server.fit(receipt) == receipt


def test_failed_partial_and_empty_searches_look_different():
    partial = call(query="arxiv:fail")
    assert not partial.is_error
    assert receipt_of(partial)["status"] == "partial"
    assert receipt_of(partial)["sources"][3]["diagnostics"] == ["HTTP 503"]

    empty = call(query="nothing")
    assert not empty.is_error
    assert receipt_of(empty)["status"] == "no_results"

    failed = call(query="nothing hn:fail")
    assert failed.is_error
    assert receipt_of(failed)["status"] == "unavailable"


def test_deadline_is_kept_and_a_late_source_is_reported():
    started = time.monotonic()
    receipt = receipt_of(call(query="github:slow", sources=["hn", "github"], deadline_seconds=1))
    assert time.monotonic() - started < 15
    assert [s["status"] for s in receipt["sources"]] == ["completed", "timed_out"]


@pytest.mark.parametrize("arguments, words", [
    ({}, ["'query' is a required property"]),
    ({"query": "  "}, ["query must be a non-empty string"]),
    ({"query": "x" * 501}, ["query:", "maxLength 500"]),
    ({"query": "q", "sources": ["bing"]}, ["sources.0:", "'bing' is not one of", "'ddg'"]),
    ({"query": "q", "sources": []}, ["sources:"]),
    ({"query": "q", "sources": ["hn", "hn"]}, ["sources:", "non-unique"]),
    ({"query": "q", "max_per_source": 11}, ["max_per_source:", "maximum of 10"]),
    ({"query": "q", "max_per_source": True}, ["max_per_source:", "integer"]),
    ({"query": "q", "deadline_seconds": 0}, ["deadline_seconds:", "minimum of 1"]),
    ({"query": "q", "deadline_seconds": 51}, ["deadline_seconds:", "maximum of 50"]),
    ({"query": "q", "max_results": 5}, ["'max_results' was unexpected"]),
    ({"query": "q", "max_results": None}, ["'max_results' was unexpected"]),
    ({"query": None}, ["query:", "'string'"]),
    ({"query": "a\x00b"}, ["query:", "control character"]),
    ({"query": "a\nb"}, ["query:", "control character"]),
    ({"query": "a\u2028b"}, ["query:", "line separator"]),
    ({"query": "a\u2029b"}, ["query:", "line separator"]),
    ({"query": "a\u0085b"}, ["query:", "control character"]),
    ({"query": "q", "sources": ["bad"] * 20_000}, ["sources:", "20 names"]),
    ({"query": "q", "sources": [f"bad{i}" for i in range(18)]}, ["sources.0:", "more problems"]),
    ({"query": "q", "z" * 5000: 1}, ["additionalProperties"]),
])
def test_bad_arguments_are_explained(arguments, words):
    result = call(**arguments)
    assert result.is_error
    assert result.structured_content is None
    text = result.content[0].text
    assert "nothing was searched" in text
    assert len(text) < 2500
    for word in words:
        assert word in text


def test_the_self_hosted_source_is_refused_before_any_search(monkeypatch):
    searched = []
    monkeypatch.setattr(mcp_server.cache, "enabled", True)  # build_server turns it off. This restores it.
    monkeypatch.setattr(product, "search", lambda *a, **k: searched.append(a))

    async def scenario():
        async with Client(mcp_server.build_server()) as client:
            return await client.call_tool(
                mcp_server.TOOL_NAME, {"query": "q", "sources": ["hn", "searxng"]}
            )

    result = anyio.run(scenario)
    assert result.is_error
    assert "nothing was searched" in result.content[0].text
    assert "'searxng' is not one of" in result.content[0].text
    assert searched == []
    assert "searxng" in product.available_sources()  # The CLI and Python keep it.


def test_null_and_whole_number_floats_are_accepted():
    result = call(query="q", sources=None, max_per_source=2.0)
    assert receipt_of(result)["result_count"] == 8


def test_crash_is_an_error_without_internal_detail():
    result = call("crash", query="q")
    assert result.is_error
    assert "not an empty result" in result.content[0].text
    assert "secret detail" not in result.content[0].text


def test_unknown_tool_is_a_protocol_error():
    async def scenario(client):
        with pytest.raises(MCPError, match="Unknown tool: other"):
            await client.call_tool("other", {})

    with_client(scenario)


def test_large_response_is_shortened_fairly_and_says_so():
    receipt = receipt_of(call(query="long", max_per_source=10, sources=OFFERED))
    assert len(json.dumps(receipt, ensure_ascii=False)) < mcp_server.MAX_RESPONSE_CHARS * 1.05
    left_out = receipt["result_count"] - len(receipt["results"])
    assert left_out > 0
    assert f"{left_out} of {receipt['result_count']} results were left out" in receipt["response_note"]
    assert {s for r in receipt["results"] for s in r["sources"]} == set(OFFERED)
    ranks = [r["rank"] for r in receipt["results"]]
    assert ranks == sorted(ranks)


def test_two_calls_at_once():
    async def both(client):
        results = {}

        async def one(query):
            results[query] = await client.call_tool(mcp_server.TOOL_NAME, {"query": query})

        started = time.monotonic()
        async with anyio.create_task_group() as group:
            group.start_soon(one, "pause a")
            group.start_soon(one, "pause b")
        return results, time.monotonic() - started

    results, elapsed = with_client(both)
    for query, result in results.items():
        assert receipt_of(result)["query"] == query
    assert elapsed < 1.9  # Each takes a second, so they overlapped.


def start_raw(*extra):
    """Speak the older handshake by hand, to see every byte on stdout."""
    process = subprocess.Popen(command(*extra), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    send(process, id=1, method="initialize", params={
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"}})
    assert json.loads(process.stdout.readline())["result"]["protocolVersion"] == "2025-06-18"
    send(process, method="notifications/initialized")
    return process


def send(process, **message):
    process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    process.stdin.flush()


def search(process, query):
    send(process, id=2, method="tools/call",
         params={"name": mcp_server.TOOL_NAME, "arguments": {"query": query}})


def test_stdout_is_only_protocol_and_closing_stdin_ends_the_server():
    process = start_raw()
    search(process, "sqlite")
    assert json.loads(process.stdout.readline())["id"] == 2
    out, err = process.communicate(timeout=10)
    assert out == ""
    assert "stray print from hn" in err
    assert process.returncode == 0


def test_closing_stdin_does_not_wait_for_a_running_search():
    process = start_raw()
    search(process, "hn:slow")
    time.sleep(0.5)
    started = time.monotonic()
    process.communicate(timeout=10)
    assert time.monotonic() - started < 5
    assert process.returncode == 0


@pytest.mark.skipif(sys.platform == "win32", reason="Windows cannot watch a pipe")
@pytest.mark.parametrize("query", [None, "pause", "hn:slow"])
def test_closing_only_stdout_ends_the_server(query):
    process = start_raw()
    if query:
        search(process, query)
        time.sleep(0.3)
    process.stdout.close()
    try:
        assert process.wait(timeout=8) == 0  # stdin is still open.
        assert "Traceback" not in process.stderr.read()
    finally:
        process.kill()
        process.stdin.close()
        process.stderr.close()
        process.wait()


def test_a_failed_write_ends_the_server_without_the_watcher():
    process = start_raw("no-watcher")
    process.stdout.close()
    search(process, "sqlite")
    try:
        assert process.wait(timeout=8) == 0
        assert "Traceback" not in process.stderr.read()
    finally:
        process.kill()
        process.stdin.close()
        process.stderr.close()
        process.wait()


def test_a_cancelled_search_leaves_the_server_working():
    process = start_raw()
    search(process, "hn:slow")
    time.sleep(0.3)
    send(process, method="notifications/cancelled", params={"requestId": 2})
    send(process, id=3, method="tools/call",
         params={"name": mcp_server.TOOL_NAME, "arguments": {"query": "sqlite"}})
    started = time.monotonic()
    while (reply := json.loads(process.stdout.readline()))["id"] != 3:
        pass
    assert time.monotonic() - started < 5
    assert reply["result"]["structuredContent"]["status"] == "ok"
    process.communicate(timeout=10)
    assert process.returncode == 0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signal")
def test_interrupt_stops_the_server_at_once():
    process = start_raw()
    process.send_signal(signal.SIGINT)
    out, err = process.communicate(timeout=5)
    assert process.returncode == -signal.SIGINT
    assert out == err == ""


def test_missing_extra_prints_the_install_command(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.setattr(sys, "argv", ["supersearch", "mcp"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert mcp_server.install_command() in captured.err


@pytest.mark.parametrize("version, requirement", [
    ("1.2.3", "'hermes-supersearch[mcp]==1.2.3'"),
    ("1.2.3+dev", "'/full/path/to/your/supersearch/checkout[mcp]'"),
])
def test_the_install_command_gets_a_version_with_the_server(version, requirement):
    assert mcp_server.install_command(version) == f"python -m pip install {requirement}"


def test_the_limits_offered_are_ones_the_search_accepts(monkeypatch):
    monkeypatch.setattr(product, "search_all", lambda *args, **kwargs: [])
    fanout_search("q" * mcp_server.MAX_QUERY_CHARS, max_per_source=mcp_server.MAX_PER_SOURCE,
                  deadline_seconds=mcp_server.MAX_DEADLINE_SECONDS)
