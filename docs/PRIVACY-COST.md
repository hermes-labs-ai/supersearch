# Privacy, network, and cost model

## Network

SuperSearch is local orchestration, not offline search. It sends your
query to each selected service, shortened for Hacker News and GitHub, and may send HTTP metadata such as user agent,
IP address, locale, and optional service credentials. DDGS may contact one or
more of its configured web backends. Selected direct adapters contact their
named public services.

`github-issues` sends the text you give it to GitHub: its words without most punctuation, at most 200
characters. Error messages often hold paths, names or keys. SuperSearch does not look for them or remove them, so
do that first. `query_sent` in the receipt shows exactly what was sent.

### What each source is told about the client

SuperSearch names itself to the public APIs of Hacker News, GitHub, arXiv and Semantic
Scholar with
`supersearch/VERSION (+https://github.com/hermes-labs-ai/supersearch)`. It sends no
browser headers to them. Up to 0.13.2 these four got the headers of a random browser.

Other sources still look like a web browser:

- `ddg`, `twitter`, `x` and `lexology` use DDGS. DDGS imitates a random browser and
  operating system, including the way that browser sets up its connection, and reads
  the results pages of several search engines. It asks Wikipedia the same way, although
  that is a public API. SuperSearch does not change this.
- `ecosia` and `startpage` are results pages, read directly. `marginalia`, `wiby` and `qwant` are data services. All of these get the
  headers of one browser, picked at random for each request.
- Fetching a result page for research, verification, `--deep` or `--raw` also sends random
  browser headers.
- The experimental `g2_reviews` and `job_board` scrapers send the user agent of one fixed
  version of Chrome. If G2 does not answer with HTTP 200, `g2_reviews` tries up to three
  other addresses for the same product.

`ssrn`, `opencorp`, `edgar` and `eurlex` are unavailable and get nothing.
`github_deep` and `github-issues` use the same name as `github`. `searxng` gets the default of the
`requests` library.

A blocked search is not repeated. Up to 0.13.2, `ecosia` and `startpage` tried once
more as a different browser after HTTP 403, 429 or 503. That retry is gone. SuperSearch
does not solve captchas. Check that a site's terms allow automated searches before you
select a source that reads its pages.

Page-fetching features such as deep verification and research can make requests
to result URLs and follow redirects. Only use these features with untrusted
inputs from a runtime whose network policy restricts destinations to those the
operator intends to reach. Treat returned text, snippets, and links as untrusted
source material when passing them to an agent.

Optional model features can send queries, results, or page excerpts to the
configured Ollama endpoint. Some integrations can hand the data to an agent
host or its model provider. Review the endpoint and host policy before enabling
these features.

Do not submit secrets, private customer data, embargoed claims, credentials, or
regulated data unless the selected services and your own policy permit it.

## Optional structural screening

`search --screen` checks returned title, URL and snippet locally after retrieval.
It does not protect the outgoing query, change what the provider or cache sees,
or screen anything sent to stderr. Retained result text and URLs are present in
stdout. Keep those outputs private. `search --screen-receipt FILE` reads a saved
receipt offline. Neither mode visits links or submits result text to a model.
See [screening decisions and limits](AGENT-INTEGRATION.md#screen-results-before-model-reuse).

## Storage

The MCP server saves nothing unless it is started with `--cache`. Everywhere else, the
DDGS wrapper can store queries and results in local JSON. Entries remain
eligible for reuse for 24 hours by default. The age limit does not erase files.
New cache directories and entries use owner-only permissions on POSIX systems.
Earlier files retain their permissions until replaced or cleared. Verify has
a separate local evaluator cache. Product V1 does not run a
SuperSearch telemetry or hosted logging service. Operating-system logs, shell
history, host agents, proxies, and upstream services remain outside that claim.

Set `SUPERSEARCH_CACHE_DIR=/an/isolated/path` to relocate the DDGS result cache
for sandboxes, CI, or disposable evaluations. Use a directory controlled by
the account running SuperSearch. To remove old DDGS entries, point the
environment variable at the same directory and run `supersearch --cache-clear`.

## Credentials

The default `ddg,hn,github,arxiv` path does not require a paid API key. GitHub
can use an optional `GITHUB_TOKEN` to improve rate limits; SearXNG uses a
user-supplied service URL. A token can also see private repositories, so SuperSearch
returns only those that GitHub marks as public and looks up nothing else about the rest.
`github_deep` reads details without the token, and `github-issues` never uses it. A login stored in `~/.netrc` is never used for
GitHub, Hugging Face or fetched pages. Never place credentials in a query or committed
receipt. SuperSearch does not promise that third-party services accept
unlimited anonymous automation.

### Experimental GitHub commands

Since SuperSearch 0.13.2, `github_comments` and `github_org` make public
requests without consulting the GitHub CLI login. They skip the default curl
configuration and add no authorization header. Expect anonymous rate limits.
These commands still run local subprocesses that inherit your environment.
Use an isolated environment without credentials for untrusted workflows.

The **0.13.1** package can use your GitHub CLI login for these two
experimental commands. Avoid them on that version if you want to keep that
login separate. The standard `supersearch search` path does not invoke these
commands. Its GitHub source still uses `GITHUB_TOKEN` when set.

## Cost

There is no SuperSearch per-query charge in this open-source candidate. Network,
machine, storage, optional local-model, and third-party service costs still
exist. “No paid key required” is therefore the precise claim; “free” or “zero
cost” is not a universal cost guarantee.
