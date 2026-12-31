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
SCHEMA = json.loads((ROOT / "docs/search-receipt-v1.schema.json").read_text())

# The real command, with sockets denied and stub sources. The query says how each one behaves.
SERVER = """
import socket, sys, time
sys.path.insert(0, sys.argv.pop(1))
def denied(*args, **kwargs): raise AssertionError("network used")
socket.socket.connect = socket.create_connection = socket.getaddrinfo = denied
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
            if "pause" in query:
                time.sleep(1)
            if "nothing" in query:
                return []
            text = "word " * 1000 if "long" in query else "snippet \\ud800"
            return [SearchResult(f"{name} {i} {query}", f"https://{name}.example/{i}", text,
                                 sources=[name]) for i in range(max_results)]
    return Stub
stubs = {name: stub(name) for name in sources._source_map()}
product._source_map = sources._source_map = lambda: stubs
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
    assert properties["sources"]["items"]["enum"] == product.available_sources()
    for status in SCHEMA["properties"]["status"]["enum"]:
        assert f"`{status}`" in tool.description


def test_returns_the_receipt_as_it_is():
    result = call(query="sqlite")
    receipt = receipt_of(result)
    Draft202012Validator(SCHEMA).validate(receipt)
    assert not result.is_error
    assert receipt["status"] == "ok"
    assert [s["name"] for s in receipt["sources"]] == list(product.DEFAULT_SOURCES)
    assert receipt["result_count"] == len(receipt["results"]) == 12
    assert receipt["results"][0]["snippet"] == "snippet ?"  # Half a surrogate pair.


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
])
def test_bad_arguments_are_explained(arguments, words):
    result = call(**arguments)
    assert result.is_error
    assert result.structured_content is None
    text = result.content[0].text
    assert "nothing was searched" in text
    assert len(text) < 1000
    for word in words:
        assert word in text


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
    receipt = receipt_of(call(query="long", max_per_source=10, sources=product.available_sources()))
    assert len(json.dumps(receipt, ensure_ascii=False)) < mcp_server.MAX_RESPONSE_CHARS * 1.05
    left_out = receipt["result_count"] - len(receipt["results"])
    assert left_out > 0
    assert f"{left_out} of {receipt['result_count']} results were left out" in receipt["response_note"]
    assert {s for r in receipt["results"] for s in r["sources"]} == set(product.available_sources())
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


def start_raw():
    """Speak the older handshake by hand, to see every byte on stdout."""
    process = subprocess.Popen(command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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
    assert "python -m pip install 'hermes-supersearch[mcp]'" in captured.err


def test_the_limits_offered_are_ones_the_search_accepts(monkeypatch):
    monkeypatch.setattr(product, "search_all", lambda *args, **kwargs: [])
    fanout_search("q" * mcp_server.MAX_QUERY_CHARS, max_per_source=mcp_server.MAX_PER_SOURCE,
                  deadline_seconds=mcp_server.MAX_DEADLINE_SECONDS)
