# Product V1 architecture

## Boundary

Product V1 is a retrieval orchestrator, not a research agent. Its stable path is
the `supersearch.search.v1` receipt emitted by `supersearch search` and returned
by `supersearch.fanout_search`.

```text
                         ┌─ DDGS (web metasearch)
query + source list ─────┼─ HN Algolia (community)
                         ├─ GitHub Search (code)
                         └─ arXiv (research)
                                   │
                     daemon thread per selected source
                                   │
                    one process-local monotonic deadline
                                   │
                  deterministic URL/provenance merge
                                   │
                  source-explicit versioned receipt
```

The default source list is `ddg,hn,github,arxiv`. Other registered sources are
available explicitly and carry their own availability and policy risks.

## Deadline and isolation

`sources.search_all` starts a daemon thread per selected source and collects
results through a queue until one overall deadline expires. It does not use a
`ThreadPoolExecutor`, whose non-daemon workers can be joined during interpreter
shutdown. A source that misses the deadline is omitted and marked `timed_out`;
threads cannot be safely killed in Python, so its in-flight socket may continue
until its own request timeout while the process continues.

DDGS asks its web engines a few at a time. Each engine gets a share of the time
left, so one that stalls cannot use up the search. An answer that arrives after
its engine's turn still counts, but its hits are listed last, and DDGS may have
asked one more engine by then. If hits run short because time did, they are
returned as `degraded` just before the deadline. The diagnostics name the engines
that never answered and, separately, those there was no time to ask. With no
hits, a web source that misses the deadline is `timed_out` like any other. An
engine is asked at most once per search and never after the deadline. If the
process cannot start another thread, engines are asked without turns, and a stall
can again cost the web hits.

DDGS's HTTP client is native code, and some releases abort the process if one of
its requests comes back while Python is shutting down. So Python's normal exit
waits for web requests still in flight, and starts no new ones. A search with a
deadline cuts its web requests off 0.1 s after that deadline, which bounds the
wait. Neither Ctrl-C nor a signal handler that calls `sys.exit()` shortens it.
Other sources are still abandoned at exit, but a diagnostic being written to
stderr is finished first. `exit_guard` does this.

This is isolation from caller latency, not cancellation of remote work.
The hidden serial mode exists for controlled comparison and explicitly marks
`deadline_enforced: false`; it is not the documented agent path.

For the CLI, once the complete JSON receipt and stderr diagnostics are flushed,
the command uses an immediate process exit. This prevents third-party client
cleanup hooks from extending the caller-visible deadline after a source has
already been marked `timed_out`. The Python API returns at the deadline but
keeps its host process alive; an abandoned adapter thread can continue until
its underlying request timeout.

## Determinism

The network and indexes are not deterministic. The orchestrator is deterministic
about the following local mechanics:

- requested source order, regardless of thread completion order;
- first-seen URL ordering within that source order;
- URL deduplication;
- ordered union of source identities for duplicate URLs;
- explicit state taxonomy: `completed`, `degraded`, `failed`, `timed_out`;
- one versioned JSON shape.

## Result and source provenance

Each merged result carries `sources`, the selected source adapters that returned
that URL in this call. This is retrieval-route provenance. It is not a claim
that an adapter authored the page, that sources are independent, or that the
snippet is a literal page excerpt.

The receipt also carries one status object per requested source. A source that
returned no matches without diagnostics is `completed` with `result_count: 0`.
A caught network/parser diagnostic and no results is `failed`. Results plus a
problem are `degraded`. An empty answer that came with a message is `failed`. A `completed` source can
hold a diagnostic that starts with `note:`. Missing the total deadline is `timed_out`.

Every source with a JSON API must answer with its result list, arXiv with an Atom feed
and EUR-Lex with SPARQL results. Anything else is a diagnostic. So is an arXiv error
entry, or an empty list from Hacker News, GitHub, arXiv or Semantic Scholar next to a
match count above zero. Records without an ID are skipped and counted in a diagnostic,
because no real link to them exists. On Ecosia and Startpage, links on a captcha page are
not results.

If GitHub sets `incomplete_results`, its search ran out of time: with results the
source is `degraded`, and with none it is `failed`, because `degraded` always means
that some results arrived.

Each source also records:

- `query_sent`: the exact query text in the request, or null if nothing was sent;
- `from_cache` and `cached_at`: whether the results came from the local cache, and
  when they were stored;
- `engines`, for web sources and SearXNG: what each engine did.

These fields were added to `supersearch.search.v1` without a new version. Every known
reader was checked on 2026-12-31. AI Counsel 0.16.2, the GPT Researcher retriever and the
Dify plugin read fields by name and ignore the version. The 0.13.2 `receipt-coverage`
command, the receipt comparison tools, the reading list, the coverage action and a
test of the Pydantic AI example accept only `supersearch.search.v1`, so a new version would have
broken all of them. Keeping it breaks only programs that validate against a schema copied
from 0.13.2 or earlier, because that file rejects unknown fields. Such a program can use the
new schema, which also accepts older receipts. Or it can delete `query_sent`,
`from_cache`, `cached_at` and `engines` from each source before it validates.

### Public repositories only

`github` and `github_deep` return only repositories that GitHub marks as public. With
`GITHUB_TOKEN`, they add `is:public` to the query, and `query_sent` shows it. A repository
in the answer that is not marked as public is dropped before anything more is requested about it.
A diagnostic gives the number dropped, not the names.

Only the search itself uses the token. A repository can turn private or move just after the
search, so `github_deep` requests issues and READMEs without any login and does not follow
redirects. It also keeps out a login stored in `~/.netrc` or `$NETRC`, which the `requests`
library would add by itself. The same holds for pages fetched by research, verification,
`--deep` and `--raw`, which do follow redirects. GitHub allows 60 requests an hour without a
login, and one `github_deep` search uses up to six. When they are used up, the remaining
details are left out and the source says so.

### Reading an answer

All sources share the same checks. An error next to an empty list or a zero total is
`failed`. An error next to results is `degraded`. In a JSON answer, an error is an error field
with content, `success: false` or a failing status.

The text in `message` and `detail` is quoted and never judged. "OK", "success" and a repeat of
the query are ignored. Next to an empty answer, any other text makes the source `failed`, with
`no results, and the source sent this message: "..."`. Next to results it is a `note:` and changes
no status. JSON answers are never cached.

Rows are checked too. An answer is `degraded` if some of its rows could not be
read, and a diagnostic gives their number. If no row could be read, the source is `failed`.
`tests/test_every_source.py` runs these cases for every registered source, and fails if a new
source is not added there.

### Unavailable sources

`ssrn`, `opencorp`, `edgar` and `eurlex` cannot be searched today. SSRN blocks automated requests.
OpenCorporates wants an API key. The SEC refused the last test request, so its format is
unconfirmed. The EUR-Lex query finds nothing. The names stay, so an existing command gets the reason instead of an
"unknown source" error. Such a source is `failed` and nothing is sent. `eurlex` can still list
five well-known laws. It is then `degraded`, and each result says that it was not searched for.
[What it takes to bring them back](LIMITATIONS.md).
`supersearch search --list-sources` lists them under `unavailable`, and the MCP tool does
not offer them.

### What each web engine did

DDGS drops every answer that is not HTTP 200 and then says "No results found." for a
block and an empty search alike. SuperSearch gives each search its own copy of the
DDGS engines and reads the status there. It changes nothing that other searches or
other users of DDGS share. `outcome` is one of:

| `outcome` | Meaning |
| --- | --- |
| `results` | The engine returned results. DDGS may have merged or cut some of them. |
| `nothing_parsed` | It answered, but no results were read. Blocked or empty, cannot tell. |
| `http_error` | Its status was not 200. 403 and 429 are blocks. DuckDuckGo also uses 202 for its bot check. |
| `error` | The request failed or the answer could not be read. |
| `no_answer` | It was asked and stayed silent. |
| `not_asked` | Time ran out before its turn. |
| `not_seen` | This DDGS release does not let SuperSearch see what the engine did. |

If a web source has fewer results than requested and an engine has the outcome
`nothing_parsed`, `http_error`, `error`, `no_answer`, `not_asked` or `not_seen`, the source is
`degraded`, its diagnostics name those engines, and nothing is cached. With enough results, a refusal
cost nothing and the source is `completed`. `engines` still shows it.

### Query shortening

Hacker News and GitHub look for every word, so a full question often matches nothing.
Longer queries are cut to the first five (Hacker News) or four (GitHub) words that are
not stop words. On 2026-12-30, eight full questions were compared with their shortened
form, four per service. Four of the eight full ones matched nothing. Where the full
question did match, the shortened one also found the right project or story. For the
other four the shortened query did return results, but most were loosely related or off topic. Shortening
lost nothing and gained little, on a sample too small to choose a better rule. So the
rule is unchanged and the receipt shows its effect.

DDGS can return relative redirects without a destination that callers can open
directly. SuperSearch skips DDGS results that lack an absolute HTTP(S) URL and
records how many it skipped in the source diagnostics. It does not cache a
response with skipped URLs as a successful lookup.

## Models

The default path calls `search_all(..., rerank=False)` and invokes no model.
The deadline-bounded CLI and `fanout_search` reject reranking because the local
Ollama embedding calls are not yet governed by the receipt's total deadline.
`LocalReranker` and legacy `search_all(..., rerank=True)` remain experimental
package capabilities, not Product V1 surfaces. Verify is a separate optional
workflow with fail-closed evaluator semantics.

## Cache

The DDGS wrapper uses a local JSON cache with a 24-hour TTL by default.
Entries are scoped to the backend, query, and requested result limit so a
repeat at a higher limit can retrieve additional results. An answer that is short
of hits because engines stalled or were never asked is not cached.
Direct source adapters in the fan-out are not cached by the orchestrator. A source
that answers from the cache has `from_cache: true`, the time in `cached_at` and a null
`query_sent`, because nothing was requested.

## Trust boundary

Search responses, HTML, snippets, titles, and fetched pages are untrusted input.
The core path does not execute returned content. Agents consuming results must
treat text as data, validate URLs before privileged fetching, and preserve the
receipt rather than converting a snippet into a fact.
