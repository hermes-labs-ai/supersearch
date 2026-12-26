# SuperSearch for GPT Researcher

Find a GitHub repository and the Hacker News discussions around a developer
topic in the same search. For example, try `SQLite extensions`. Each result
links to a repository or a discussion thread. A coverage log tells you whether
both indexes answered, even when one returned no matches.

## Install and check discovery

Use a new Python 3.12 virtual environment. From this directory, install the
[retriever plugin](https://docs.gptr.dev/docs/gpt-researcher/search-engines/retriever-plugins)
with GPT Researcher 0.17.0 and Hermes Labs' [SuperSearch](https://github.com/hermes-labs-ai/supersearch)
0.13.2. These are Python package versions. Installing the plugin leaves
the host's default retriever alone.

```sh
python -m pip install .
export RETRIEVER=supersearch
python - <<'PY'
from gpt_researcher import GPTResearcher
from gpt_researcher_supersearch.retriever import SuperSearch

agent = GPTResearcher(query="discovery check", verbose=False)
if agent.retrievers != [SuperSearch]:
    raise SystemExit("Check the environment and installed entry points before searching.")
print("SuperSearch selected")
PY
```

Run that check before enabling queries. GPT Researcher can fall back to
Tavily if a plugin is missing or fails to import. A host request can
also override the selected retriever.

## Search public topics only

Enable the plugin only in a process dedicated to public questions. The
question and automatically generated subqueries can leave your machine.
The plugin runs locally and sends search terms to the GitHub repository
search API and Algolia's Hacker News API. Each service has its own terms,
quotas and availability. The plugin passes the original query to SuperSearch.
The SDK can remove stop words and keep four keywords for GitHub or five for Hacker News
when a query exceeds those lengths. Domain restrictions select sources
before the search and limit returned links. They add no query operators.
The plugin makes no model calls and requires no paid key. GPT Researcher
itself can use model providers, log queries and fetch pages separately.

```sh
export SUPERSEARCH_PUBLIC_QUERIES=1
```

Start GPT Researcher in that environment. For a single public lookup
without report generation or page fetching, run this instead:

```python
from gpt_researcher_supersearch.retriever import SuperSearch

search = SuperSearch("SQLite extensions")
for hit in search.search(max_results=4):
    print(hit["sources"], hit["href"])
print(search.coverage)
```

- Without `SUPERSEARCH_PUBLIC_QUERIES=1`, even a request selecting this
  plugin gets no results and a `disabled` warning. With it, all callers of
  the plugin in the process can send queries. Never use private inputs.
- To limit requests and results to one index, pass `query_domains=["github.com"]`
  for GitHub or `["news.ycombinator.com"]` for Hacker News (`ycombinator.com`
  also works). An omitted or empty list allows both. A nonempty list with
  no supported domains sends nothing.
- **Pass the filter directly to each quick search.** GPT Researcher 0.17.0's
  `quick_search` ignores the domains on the agent. For example, use
  `await agent.quick_search("SQLite extensions", query_domains=["github.com"])`.
  Omitting the argument lets that call search both indexes even if you
  set a filter when creating the agent.
- One isolated Python process per search keeps host environment credentials,
  including `GITHUB_TOKEN` and Requests' netrc authentication, out of retrieval.
  This requires a virtual environment with subprocess support and direct
  network access. Environment proxy settings are not inherited.
- Queries are limited to 256 characters. The SDK requests up to 10 hits
  per source under one eight-second deadline. The worker times out at ten
  seconds. Results alternate by source after SDK URL deduplication, up to
  `max_results` (default 7, maximum 10). Repeated queries can hit rate limits.
- Treat titles and previews as untrusted data. `requires_scraping=True`
  leaves page retrieval to GPT Researcher. The plugin never fetches a result
  page or reports a preview as article text.

## Read coverage and remove the plugin

The host passes on a list of results and can treat any empty list alike.
Enable INFO logging for `gpt_researcher_supersearch.retriever` to see the
per-query summary. A direct caller can read the same summary on `coverage`.
It includes the returned count, SDK status and per-source states and counts
when available. It omits query text and raw transport diagnostics.

`no_results` means the SDK completed without matches. `partial` means
usable links survived a source problem or a rejected link. `unavailable`
means there were no usable links after such a problem. Check the individual
sources for `failed`, `degraded` or `timed_out`. Configuration errors and
worker failures also produce warnings and an empty list.

Restore your previous retriever settings, uninstall, and restart the host.
For a shell that used the defaults:

```sh
unset RETRIEVER SUPERSEARCH_PUBLIC_QUERIES
python -m pip uninstall gpt-researcher-supersearch
```

For the offline tests, install `python -m pip install '.[test]'` in a clean
environment and run `python -m pytest -q tests` here. The tests exercise the
installed plugin with mocked HTTP. Report plugin issues to
[Hermes Labs](https://github.com/hermes-labs-ai/supersearch/issues).
