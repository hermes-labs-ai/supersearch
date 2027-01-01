<!-- mcp-name: io.github.hermes-labs-ai/supersearch -->

# SuperSearch

**Nine results came back. Did you miss any because a source failed?**

SuperSearch sends one query to the web, GitHub, Hacker News and arXiv at the same time. You get
the links with a status and a result count for each source, as a table to read or as JSON for programs.
Use it from the terminal, from Python or in an agent app. It needs no API key.

**Before:** a plain list of nine links about SQLite vector search. Nothing says that arXiv never answered.

**After:** the same search with `supersearch search "..." --format table`.

```text
web (ddg)     completed   3
hn            completed   3
github        completed   3
arxiv         failed      0   arXiv search error: HTTPSConnectionPool(...timed out. (connect timeout=10)'))

1. [ddg] Introducing sqlite-vec v0.1.0: a vector search SQLite extension that...
   https://alexgarcia.xyz/blog/2024/sqlite-vec-stable-release/index.html

...

partial: 9 results. Incomplete, because of: arxiv.
```

This is a [recorded search](https://raw.githubusercontent.com/hermes-labs-ai/supersearch/v0.13.0/product_evaluation/results/live-final/Q2.serial.json)
from July 2026, printed by the code of 0.15.0. The long arXiv reason is shortened here, and eight more results are left out.

## Install and search

You need Python 3.10 or later. Your query goes to public search services.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install hermes-supersearch==0.15.1
supersearch search "SQLite vector search extension sqlite-vec" --format table
```

Look at the sources before you read the links. Without `--format table` you get the same search as
JSON, which also has the snippets. If you have
[uv](https://docs.astral.sh/uv/getting-started/installation/), this runs the same search without installing anything first:

```bash
uvx hermes-supersearch==0.15.1 search "SQLite vector search extension sqlite-vec" --format table
```

**Looking up an error message?** Name the optional source `github-issues`, new in 0.15.0.

**Your text goes to GitHub.** Remove paths, names and keys from it first, because SuperSearch does not do that for you.
Leave out line numbers too, because GitHub also matches them with issue numbers. If every issue found has its number in
your text and fewer than half of your other words, the source is `degraded` and says so.

```bash
supersearch search "ReferenceError: require is not defined in ES module scope, you can use import instead" --sources github-issues --format table
```

It sends the words without most punctuation, at most 200 characters, and shows exactly what it sent. Titles say
whether an issue is open or closed, and pull requests are left out. It needs no login and uses none. Without one,
GitHub allows about ten searches a minute. After that the source is `failed`, with the time to try again if GitHub gives it.

It is for error messages, not for general questions. We looked at the first five results for ten error texts and ten
questions on January 1, 2027. One AI reviewer judged them from title and body:

| Searches with at least one useful result | `github-issues` | `github` (repositories) |
| --- | --- | --- |
| Error texts (an issue counts if it has this error and names a cause or fix, a repository if it is about this error) | 6 of 10 | 2 of 10 |
| General questions | 7 of 10 | 5 of 10 |

An issue with the same error, with or without a fix, came up for 9 of the 10 error texts. For the questions only 18 of
50 issues were useful, against 23 of 28 repositories. The sample is small, and the same reviewer also chose the error texts and
built the source.

The package is [`hermes-supersearch`](https://pypi.org/project/hermes-supersearch/). Both `supersearch`
and `hermes-supersearch` run the same CLI. The second name lets `uvx` run the package directly.

**What it can't do:** get past a block or a rate limit. If the web source says `failed`, it may have
been blocked or may have found nothing, and SuperSearch often can't tell which. Zero results from a source
is not proof that nothing exists.

## Use it in an agent app (MCP)

For Claude Code, with [uv](https://docs.astral.sh/uv/getting-started/installation/) installed, run this once and start a new session:

```bash
claude mcp add --scope user supersearch -- uvx --from 'hermes-supersearch[mcp]==0.15.1' supersearch mcp
```

The first start downloads the packages. If `/mcp` shows the server as failed, reconnect it there. Then ask:

```text
Use SuperSearch to find SQLite extensions for vector search. Which sources answered?
```

Claude gets the links and a status for each source. When we asked this on December 31, 2026, GitHub
had hit its rate limit, and the answer said so:

```text
web (ddg)     completed   5
hn            completed   5
github        failed      0   GitHub search throttled: HTTP 403
arxiv         completed   2
```

Claude then searched GitHub again on its own and got five results. Your results will differ.

[Set it up in Claude Desktop, Codex, Cursor or VS Code](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#mcp-server).
The server has one search tool and saves no results on your computer. For agents that read skills instead, see
[Install the agent skill](#install-the-agent-skill).

## Try it without installing, and other tasks

**[Where did three papers go?](https://hermes-labs-ai.github.io/supersearch/START.html)**
Replay two recorded SQLite searches. The same query returned 12 links
when arXiv answered and nine when it timed out. The settings differed,
so the replay cannot tell us why the connection timed out.

**[Try the same query live](https://hermes-labs.ai/supersearch#q=SQLite%20vector%20search%20extension%20sqlite-vec%20USearch).**
Review or edit the text, then choose **Search sources** to send it to public
providers. Check which sources answered. Pin links and
[export a reading list for Zotero or Pandoc](https://hermes-labs.ai/supersearch#reading-list).
Check each source before citing it.

**[Install the local Python library and CLI](https://github.com/hermes-labs-ai/supersearch#five-minute-quickstart).**
The default `search` command needs **no paid search key and no LLM**.
It returns evidence you can check, merging duplicate URLs and listing their sources.

[Download the offline kit](https://hermes-labs-ai.github.io/supersearch/supersearch-offline.zip),
[verify the ZIP](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#verify-the-offline-kit)
and open `START.html`. **Repeat the outage** simulates a third run with
the same nine links and the same missing source.

Start a [new search](https://hermes-labs.ai/supersearch) or
[explore OpenTelemetry](https://hermes-labs.ai/supersearch#plan=%5B%22OpenTelemetry%20GenAI%20semantic%20conventions%22%2C%5B%5B%22Instrumentation%22%2C%22opentelemetry%20genai%20instrumentation%22%2C%5B%22github%22%5D%5D%2C%5B%22Practitioner%20discussion%22%2C%22LLM%20tracing%22%2C%5B%22hn%22%5D%5D%5D%5D).
Review the GitHub and Hacker News variants, then choose **Run coverage**.
You can share your edited queries. Opening a link leaves the search idle.

Choose **Download full receipt** or save JSON from `supersearch search`
or `supersearch batch`. [Open a saved search locally](https://hermes-labs-ai.github.io/supersearch/compare.html)
to see which providers answered. Choose **Show titles and URLs** to filter
by query and provider, then
[save selected references as CSL JSON](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#build-a-reading-list-from-one-file).
Already have a bibliography? [Check it alongside earlier CSL JSON exports](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#check-a-reading-list-for-existing-urls)
and export just the selected results without a URL match.
Add a second receipt with the same first query to compare coverage and changed URLs.
The page also [works offline](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#compare-browser-exports).

| Task | Start here |
| --- | --- |
| Search public sources under one deadline | [Run a query](#five-minute-quickstart) |
| Add an extra check of result text before an agent reads it | [Turn on Little Canary](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#screen-results-before-model-reuse). It is advisory and can miss hidden instructions. |
| Check which providers answered without another request | [Inspect a receipt](#inspect-a-search-receipt) |
| Run a search or review saved coverage in Claude Code | [Choose a plugin](#choose-a-claude-code-plugin) |
| Review changed URLs in two full receipts | [Compare web, CLI and batch searches locally](https://hermes-labs-ai.github.io/supersearch/compare.html) |
| Find a provider that dropped out of a scheduled search | [Compare two saved runs with Python alone](https://hermes-labs-ai.github.io/supersearch/#cli) |
| Fail a workflow when a saved search loses provider coverage | [Check full receipts in GitHub Actions](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#check-coverage-in-github-actions) |
| Find a persistent outage and see when coverage recovered | [Review up to 32 runs locally](https://hermes-labs-ai.github.io/supersearch/compare.html#history) or [automate with Node.js](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#track-coverage-across-runs) |
| Export references missing from a bibliography without another search | [Run the offline reading-list command](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#automate-a-reading-list) |
| Check whether added URLs could reflect a provider recovering | [Compare recurring searches with `--since`](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#monitor-a-recurring-search) |
| Repeat a search in your workflow | [Agent skill](#install-the-agent-skill) or [Python API](#python-api) |
| Search from an agent app that cannot run shell commands | [Add the MCP server](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#mcp-server) to Claude Desktop, Claude Code, Codex, Cursor or VS Code |

## Five-minute quickstart

Install with Python 3.10 or newer. Live queries need network access.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install hermes-supersearch==0.15.1
supersearch --version
```

In Python, import it as `supersearch`.

To try the receipt tools without contacting search providers,
[inspect a recorded receipt](https://github.com/hermes-labs-ai/supersearch#inspect-a-search-receipt).

List the available sources:

```bash
supersearch search --list-sources
```

Run the SQLite query against four public sources with one 12-second deadline.
Use a fresh directory to avoid overwriting an existing `receipt.json`.

```bash
supersearch search \
  "SQLite vector search extension sqlite-vec USearch" \
  --sources ddg,hn,github,arxiv \
  --max-per-source 3 \
  --deadline 12 \
  --pretty > receipt.json
```

The command saves a receipt even when retrieval is unavailable (exit `3`);
invalid requests exit `2`. Inspect the saved receipt and source states before
assuming an empty result means no matches. Full exit semantics are in the
[agent integration guide](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#cli-contract).

### Inspect a search receipt

Use your saved `receipt.json` directly. To try the recorded example instead, run the download in a fresh directory to avoid overwriting your live receipt. It uses the same
SQLite query. Downloading it requires access to GitHub. The inspection commands
run locally.

```bash
curl --fail --location --output receipt.json \
  https://raw.githubusercontent.com/hermes-labs-ai/supersearch/v0.13.0/product_evaluation/results/live-final/Q2.serial.json
```

SuperSearch 0.11.1 treats `receipt-coverage` as a live search query.
Use 0.12.0 or later for offline inspection. Choose a new output path.
The shell can overwrite an existing `coverage.json` even if the receipt
is invalid. Run both lines together in a POSIX shell:

```bash
supersearch --help | grep -Fq 'supersearch receipt-coverage ' &&
  supersearch receipt-coverage receipt.json > coverage.json
```

If the installed CLI lacks the command, the check exits nonzero and leaves
the output file untouched. When online, follow the pinned installation
steps above in a fresh virtual environment. Read the summary only after
a successful run.

`coverage.json` records the overall status and deduplicated result count, plus
each source's status and count before cross-source deduplication. It omits the
query, results, diagnostics, and timestamps; it does not rerun the search.
A completed source with zero matches is distinct from a failed source. Use
`-` instead of a filename to read the receipt from stdin.

For a saved batch, check that your build advertises the option before
passing a file. This works offline and prints to the terminal.

```bash
supersearch --help | grep -Fq 'supersearch receipt-coverage [--batch]' &&
  supersearch receipt-coverage --batch batch.json
```

In `supersearch.batch-coverage.v1`, match each query ID to its position in
the original batch, starting at 1. Each angle that returned a receipt has
a nested `coverage` summary, even if all its sources failed. A failed worker,
a timeout or an angle that never started has `null` coverage and its own
status. The overall count includes a URL only once across all angles.
Invalid input exits with code 2 and prints no summary.

The recorded receipt was captured with SuperSearch 0.11.0. It has status
`partial` and nine results. DDG, Hacker News, and GitHub completed with three
results each. arXiv failed. The original receipt's `results[].sources` shows
which providers returned each URL.

In a separate Python search, Hacker News responded with zero matches.
[See how that differs from the SQLite timeout](https://hermes-labs.ai/supersearch/retrieval-coverage)
or [inspect the saved records](https://github.com/hermes-labs-ai/supersearch/blob/main/product_evaluation/results/live-final/README.md).

[Compare the two SQLite runs](https://hermes-labs-ai.github.io/supersearch/#compare).
The parallel run returned the same nine URLs plus three arXiv papers.
Read the titles and decide which ones help you choose a SQLite extension.

**Did a scheduled search drop a provider?** [Download the offline comparison and two recordings](https://hermes-labs-ai.github.io/supersearch/#cli).
With Python 3.10 or later, [verify the download](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#verify-the-portable-comparison)
and compare the saved runs in one directory.

```sh
python3 -I -S compare.pyz Q2.parallel.json Q2.serial.json
```

Look for `arxiv` in `lost_completion`. With your own recordings, you can
[fail a CI job when a single query in a batch loses a provider](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#compare-a-saved-batch),
even if both runs report `ok`. The tool runs locally without installing SuperSearch.

Inspect availability and a few results from the original receipt:

```bash
python - <<'PY'
import json

receipt = json.load(open("receipt.json"))
print(receipt["status"])
for source in receipt["sources"]:
    print(source["name"], source["status"], source["result_count"])
for result in receipt["results"][:3]:
    print(result["sources"], result["title"], result["url"])
PY
```

The [five-minute showcase](https://github.com/hermes-labs-ai/supersearch/blob/main/product_evaluation/FIVE-MINUTE-SHOWCASE.md) uses the
same path and calls out what every field does and does not mean.
The [0.12.0 live query report](https://github.com/hermes-labs-ai/supersearch/blob/main/product_evaluation/2026-12-05/REPORT.md) shows
how a failed provider and a completed provider with zero results appear in the
same receipt, with commands to rerun the fixed comparison.

## The recurring job

Use SuperSearch when an agent or engineer needs to scout several kinds of
public evidence under a bounded latency budget:

- find migration guidance across web docs, GitHub, and practitioner discussion;
- map an unfamiliar open-source landscape without searching each surface by hand;
- collect standards, implementations, and community context before analysis;
- feed source URLs and snippets into an agent through a framework-neutral JSON
  or Python contract.

If one web index is sufficient, call that index directly. If you need a hosted
answer engine, managed crawling, an SLA, or a comprehensive research report,
use a service built for that job. SuperSearch is the local fan-out layer between
those two cases.

### Choose a Claude Code plugin

Both plugins register `/supersearch:supersearch`. In Claude Code 2.1.346,
enabling both showed a single command. Run `claude plugin list` and keep
only the plugin for your task enabled.

**Search public sources.** Install `supersearch@supersearch` from the
[host table](#install-the-agent-skill). The selected providers receive your
query. You need the SuperSearch CLI or `uvx`.

**Review a saved search.** [SuperSearch Coverage Review](https://hermes-labs.ai/supersearch#claude-coverage)
works from a pasted summary and runs no searches. Install it from the
Anthropic plugin directory:

```bash
claude plugin install supersearch-coverage-review@anthropic-plugin-directory
```

In a fresh session, use `/supersearch:supersearch`. Paste only the
[coverage.json](#inspect-a-search-receipt) summary and the source names you
expected. Keep the full receipt local. For the recorded example, ask “Which
of ddg, hn, github and arxiv failed?” Expect arXiv to be marked failed,
with three results each from the other sources.

**Already installed both at user scope?** To switch from live search to
coverage review, run:

```bash
claude plugin disable supersearch@supersearch
claude plugin enable supersearch-coverage-review@anthropic-plugin-directory
```

To switch back to live search:

```bash
claude plugin disable supersearch-coverage-review@anthropic-plugin-directory
claude plugin enable supersearch@supersearch
```

After either switch, confirm the enabled ID with `claude plugin list` and
start a fresh session.

### Install the agent skill

The repository root is a portable [Agent Plugin](https://agent-plugins.org/) with
a `plugin.json` manifest and the single skill
[`skills/supersearch/SKILL.md`](https://github.com/hermes-labs-ai/supersearch/blob/main/skills/supersearch/SKILL.md). Skill installers
can use that skill directly.

**Opening a saved receipt?** Update the skill and CLI together. Since 0.13.2 the
skill checks for offline support before running `receipt-coverage`. If you
have an older copy, use the [manual check](#inspect-a-search-receipt)
before asking an agent to inspect a saved file.

| Host | Install | Read back |
| --- | --- | --- |
| [Claude Code for live search](#choose-a-claude-code-plugin) | `claude plugin marketplace add hermes-labs-ai/supersearch && claude plugin install supersearch@supersearch` | `claude plugin list` |
| OpenAI Codex CLI | `codex plugin marketplace add hermes-labs-ai/supersearch && codex plugin add supersearch@supersearch` | `codex plugin list` |
| [APM](https://microsoft.github.io/apm/) for Codex | `apm install 'hermes-labs-ai/supersearch/skills/supersearch#v0.15.1' --target codex` | `apm deps list` |
| GitHub Copilot CLI | `copilot plugin marketplace add hermes-labs-ai/supersearch && copilot plugin install supersearch@supersearch` | `copilot skill list` |
| Gemini CLI | `gemini extensions install https://github.com/hermes-labs-ai/supersearch --ref main` | `gemini extensions list` |
| [Pi](https://pi.dev/packages/@hermes-labs/supersearch-pi) | `pi install npm:@hermes-labs/supersearch-pi` | `pi list` |
| [Oh My Pi](https://github.com/can1357/oh-my-pi) | [Install the npm skill](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#oh-my-pi) | `omp skill list --json` |
| [Nous Hermes Agent Marketplace](https://hermesagent.com/marketplace/supersearch-public) | `hermes plugins install supersearch-public` | `hermes plugins list` |
| Nous Hermes Agent portable skill | `hermes skills install hermes-labs-ai/supersearch/skills/supersearch` | `hermes skills list` |
| [nanobot 0.5.0](https://github.com/HKUDS/nanobot/blob/v0.5.0/docs/webui.md#skills) | In the local WebUI, open **More → Skills → Marketplace**. Choose **skills.sh**, search for `supersearch`, and review and install the [Hermes Labs result](https://www.skills.sh/hermes-labs-ai/supersearch/supersearch). | Select `$supersearch` in the composer. |
| Any skills-compatible agent | `npx skills add hermes-labs-ai/supersearch --skill supersearch` | `npx skills list` |

Claude Code reads `.claude-plugin/marketplace.json` and
`.claude-plugin/plugin.json`; Codex reads `.agents/plugins/marketplace.json`
(entry `./`) and `plugin.json`; Gemini CLI reads `gemini-extension.json` and
discovers the skill under `skills/`. Pin `--ref v0.15.1` for a reproducible Gemini
installation, or use `--ref main` to follow development.

Pi installs the skill from [npm](https://www.npmjs.com/package/@hermes-labs/supersearch-pi).
To pin the Git release instead, run
`pi install git:github.com/hermes-labs-ai/supersearch@v0.15.1`.
Both routes require a separate CLI. Put `supersearch` on Pi’s `PATH`
with `python -m pip install 'hermes-supersearch==0.15.1'`, or provide `uvx` so
the skill can run the pinned CLI on demand. Start Pi and run
`/skill:supersearch` with a public query. The selected search services receive
the query.

In Pi 1.8.0, a `supersearch` skill that another installer copied into
`~/.agents/skills/` or a trusted project's `.agents/skills/` takes precedence over
the package. Remove that copy, or keep it at the same release, so Pi runs the pin
you expect.

The APM command installs the tagged skill into `.agents/skills/` for Codex.
To share the same revision, commit `apm.yml` and `apm.lock.yaml`. In a fresh
checkout, run `apm install --frozen --target codex` and check `apm deps list`.
Install the CLI separately.

GitHub Copilot CLI uses the same repository marketplace as Claude Code. The
marketplace command is the supported route as Copilot phases out direct plugin
installs. Look for the enabled `supersearch` skill after installation.

**Nous Hermes Agent** · Choose one route for your task. Review the install
prompt, then open a new CLI session. Both routes send queries to public
providers. Keep private details out of the question.

- **Marketplace plugin** · For web, Hacker News and arXiv, enable the plugin
  and try this public question.

  ```text
  /supersearch-public:supersearch-public When did Python remove distutils? Report which sources answered.
  ```

  The plugin runs a pinned version of SuperSearch through `uvx`.

- **[Portable skill](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills)** ·
  For a custom source mix or a saved receipt, confirm the skill appears in
  `hermes skills list` and use `/supersearch`.

Use the full plugin command even if a shorter one works. In Hermes Agent
1.0.3, the CLI expanded `/supersearch` to the plugin when it was the only
match. After we added the portable skill, the same command loaded that skill.

On the nanobot gateway host, the Marketplace needs Node.js and `npx` to install
the skill instructions. Install the CLI separately and make `supersearch`
available on the gateway's command PATH. To verify the pinned release, run
these commands in the corresponding Python environment. Keep the workspace
restricted and use your existing command allowlist.

```bash
python -m pip install 'hermes-supersearch==0.15.1'
supersearch search --version
```

The skill uses the installed `supersearch` command. Its fallback is
`uvx --from hermes-supersearch==0.15.1 supersearch search 'query'`.
Agents can inspect provider status before deciding which pages to open or
which search angles to try next.

## Product boundary

This repository is the open Apache-2.0 retrieval kernel: source adapters,
deadline containment, URL deduplication, source-state reporting, the
`supersearch.search.v1` contract, and the local CLI/Python API.

Hermes Labs is separately developing a managed evidence-packet layer that can
turn a research objective into multiple query families, inspect selected pages,
retain passage-level provenance, expose coverage gaps, and optionally produce a
cited synthesis. That compiler, its evaluation corpus, hosted operations, and
enterprise controls are not part of this repository or the PyPI package.

The [recorded CLI search](https://hermes-labs-ai.github.io/supersearch/)
shows how the open retrieval kernel reports a failed source alongside nine results.
Research teams evaluating the managed workflow can contact
[`info@hermes-labs.ai`](mailto:info@hermes-labs.ai).

Confirm the installed version without starting a search:

```bash
supersearch --version
```

Outputs the version number as plain text:

```
0.15.1
```

To search and receive structured results, run:

```bash
supersearch search "query"
```

Without `--format table`, the search command writes exactly one versioned JSON document to stdout:

```json
{
  "schema_version": "supersearch.search.v1",
  "status": "partial",
  "sources": [
    {"name": "ddg", "status": "completed", "result_count": 3, "diagnostics": [],
     "query_sent": "query", "from_cache": false, "cached_at": null},
    {"name": "github", "status": "failed", "result_count": 0, "diagnostics": ["..."]}
  ],
  "results": [
    {
      "rank": 1,
      "title": "...",
      "url": "https://...",
      "snippet": "...",
      "sources": ["ddg", "hn"],
      "score": null
    }
  ]
}
```

`partial` is a usable result with at least one degraded, failed, or timed-out
source. `unavailable` means source failures prevented any result. A completed
source with zero matches is reported separately from a failed source.

Since 0.14.0, each source also shows the exact query it was sent and whether its
results came from the local cache. If a web
search finds nothing, the receipt lists what each engine answered. Some engines block
with a normal-looking page, and then it says "blocked or empty, cannot tell". If it
finds fewer results than you asked for and an engine refused or sent nothing readable, the
source is `degraded`.

## Search a question from several angles

Give the CLI the searches you want to run and a shared time budget.

```bash
supersearch batch \
  "Python 3.14 free-threading official support PEP 779" \
  "Python free-threaded build compatibility extension packages" \
  --sources ddg,hn,github --deadline 12 --pretty
```

The `supersearch.batch.v1` receipt retains each query's results and provider
status. Its merged list groups identical URLs and records which queries and
providers returned each. SuperSearch invokes no model here. The caller supplies
the angles and uses the evidence to decide what to read next.

See the [batch contract](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#search-several-angles) for
timeouts, ranking, and the Python API.

## Python API

```python
from supersearch import fanout_search

receipt = fanout_search(
    "RFC 9116 security.txt well-known path",
    sources=["ddg", "hn", "github", "arxiv"],
    max_per_source=3,
    deadline_seconds=12,
)

if receipt["status"] in {"ok", "partial"}:
    for result in receipt["results"]:
        print(result["sources"], result["url"])
```

The JSON contract is documented in
[`docs/search-receipt-v1.schema.json`](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/search-receipt-v1.schema.json).

### Integration examples

- [The AI Counsel v0.16.3](https://github.com/jacob-bd/the-ai-counsel/releases/tag/v0.16.3) offers SuperSearch as an optional search provider, for papers or for public sources you pick. [Try it or adapt the receipt to your own search provider](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#adapt-a-receipt-to-a-search-provider).
- [Dify Marketplace plugin](https://marketplace.dify.ai/plugin/roli-lpci/supersearch) searches arXiv and Hacker News for public topics. [Import the example workflow](https://github.com/hermes-labs-ai/supersearch/tree/main/examples/dify) to see the matches and coverage for each source.
- [Pydantic AI function tool](https://github.com/hermes-labs-ai/supersearch/blob/main/examples/pydantic-ai/README.md): an approved
  public query, source status, and offline synthetic tests.
- [Known-item provenance](https://github.com/hermes-labs-ai/supersearch/blob/main/examples/known-item-provenance/README.md): an offline
  fixture showing URL deduplication and contributing sources.
- [Framework-neutral agent integration](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md): CLI exit
  codes and Python receipt handling.

The [Jupyter evidence example](https://github.com/hermes-labs-ai/supersearch/blob/main/examples/supersearch_evidence.ipynb) compares
provenance and coverage across partial and unavailable searches with synthetic
connectors. Install into an active Python environment. The notebook then runs offline.

```sh
python -m pip install 'hermes-supersearch==0.14.0' 'nbclient==0.10.2' 'ipykernel==6.29.5'
jupyter execute --kernel_name python3 --timeout 25 \
  --output '{notebook_name}-executed' examples/supersearch_evidence.ipynb
```

Open `examples/supersearch_evidence-executed.ipynb` to see both tables.

Existing low-level callers can still use `supersearch.sources.search_all` and
`SearchResult` directly.

## Architecture

```text
query
  ├─ DDGS metasearch ───────────────┐
  ├─ Hacker News API ───────────────┤
  ├─ GitHub Search API ─────────────┼─ one monotonic deadline
  └─ arXiv API ─────────────────────┘
                                      ↓
                         URL dedupe + provenance merge
                                      ↓
                     supersearch.search.v1 JSON receipt
```

Each source runs on a daemon thread. The caller waits on one monotonic total
deadline, not the sum of per-source timeouts. A late source is abandoned for
that call; fast siblings still return. Output order is re-keyed to the requested
source order before merging, so thread completion order does not reorder the
receipt.

DDGS itself can query several web backends. SuperSearch adds direct code,
community, academic, regulatory, and company surfaces around that web layer.
See [architecture](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/ARCHITECTURE.md) and the inspected
[capability map](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/CAPABILITY-MAP.md).

## Core, optional, and experimental

| Tier | Surface | Model/key requirement |
|---|---|---|
| Core | `supersearch search`, `fanout_search`, deadline fan-out, dedupe, provenance, source status | No LLM; no paid key for defaults |
| Experimental | legacy `LocalReranker` / `search_all(..., rerank=True)` | Local Ollama embedding model requested; outside the Product V1 total-deadline contract |
| Optional | `supersearch verify` source-bound evidence receipt | Local Ollama evaluator for positive verdicts; otherwise fail-closed `UNVERIFIED` |
| Optional | `supersearch mcp`, the same search as an MCP tool | The `[mcp]` extra; no LLM or key |
| Optional | `github-issues`, GitHub issues by error message, only when you name it | No key or login |
| Optional | authenticated GitHub and self-hosted SearXNG sources | User-supplied credential or service |
| Experimental | `research`, intelligence routing, query expansion, scraper utilities | Mixed; some paths use local models |

The older positional command `supersearch "query"` remains for compatibility,
but it reranks and summarizes through local-model-oriented code and is not the
Product V1 entry point. A bare word or a typo such as `supersearch serach foo` exits 2.
A single word followed only by legacy options still starts a search.
An option this form does not know, such as `--sources`, also exits 2. The message names it and, where possible, shows the command to run instead.
[How the first argument is read](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md#commands-and-legacy-queries).

## What it refuses to claim

SuperSearch does not claim that:

- a result, snippet, or `SUPPORTED` Verify verdict is true or certified;
- its indexes are broader, fresher, faster, or more relevant than hosted APIs;
- every public source permits unlimited automated use or will remain available;
- a completed search is exhaustive;
- source provenance proves authorship, independence, or authority;
- the default cache is a freshness guarantee.

Verify verdicts describe a relationship between a claim and named retrieved
evidence. They are not general truth judgments. Read the
[Verify receipt contract](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/verify-receipt-v1.md).

## Network, privacy, freshness, and cost

Queries leave the machine and are sent to the selected public services. Those
services can log, rate-limit, personalize, or block requests under their own
terms. SuperSearch has no telemetry service and requires no SuperSearch account.
Do not send secrets or private claims to public sources.

The default path has no SuperSearch per-query fee and requires no paid API key,
but it still uses your network and compute. Optional services, credentials, or
local models have their own costs. DDGS-backed queries may be served from a
local JSON cache for up to 24 hours. Direct fan-out sources bypass that cache.
SuperSearch names itself to the Hacker News, GitHub and arXiv APIs. Its web source
imitates a browser. The privacy page lists what every source is told.
Set `SUPERSEARCH_CACHE_DIR` to an isolated directory for a sandbox. See the
[privacy and network model](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/PRIVACY-COST.md) for on-disk retention, page
fetching, and optional model endpoints.

## Alternatives

SuperSearch is not a replacement for every search product:

| Need | Better fit |
|---|---|
| direct free web metasearch with its own CLI/MCP | DDGS |
| a broad, operator-controlled metasearch service | SearXNG |
| managed search/extraction with accounts, quotas, and vendor infrastructure | Tavily, Exa, or Firecrawl |
| local heterogeneous fan-out with one total deadline and source-state receipts | SuperSearch |

The source-bound [comparison notes](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/MARKET-NOTES.md) record official links,
retrieval date, and dimensions. They make no cross-product ranking-quality or
truth-accuracy claim.

## Installation and distribution truth

SuperSearch supports Python 3.10+ and currently declares `ddgs`,
`requests`, `numpy`, `lxml`, and `httpx`. Numpy and httpx mostly serve optional
local-model paths; they remain base dependencies, so the
README does not pretend the wheel is slimmer than it is.

PyPI already has a case-insensitive `Super-Search` distribution. The public
distribution is therefore `hermes-supersearch`, while the import, CLI command,
and public repository remain `supersearch`.

## Tests

```bash
python -m pip install -e '.[test]'
python -m pytest
```

Offline tests cover result merging, deterministic parallel/serial equivalence,
deadline containment, source-status honesty, JSON parseability, Verify receipt
semantics, and optional workflows. Live model tests remain opt-in.

## About

SuperSearch is developed by [Hermes Labs](https://hermes-labs.ai), an independent AI research and
agentic infrastructure company building the reliability layer for autonomous systems.

[![CI](https://github.com/hermes-labs-ai/supersearch/actions/workflows/ci.yml/badge.svg)](https://github.com/hermes-labs-ai/supersearch/actions/workflows/ci.yml)

## Project documents

- [Agent integration](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/AGENT-INTEGRATION.md)
- [Architecture](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/ARCHITECTURE.md)
- [Distribution plan](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/DISTRIBUTION.md)
- [Limitations](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/LIMITATIONS.md)
- [Privacy, network, and cost](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/PRIVACY-COST.md)
- [Privacy policy for the hosted SuperSearch demo](https://hermes-labs.ai/privacy)
- [Roadmap](https://github.com/hermes-labs-ai/supersearch/blob/main/docs/ROADMAP.md)
- [Product evaluation](https://github.com/hermes-labs-ai/supersearch/blob/main/product_evaluation/README.md)
- [Contributing](https://github.com/hermes-labs-ai/supersearch/blob/main/CONTRIBUTING.md), [security](https://github.com/hermes-labs-ai/supersearch/blob/main/SECURITY.md), and [Apache-2.0 license](https://github.com/hermes-labs-ai/supersearch/blob/main/LICENSE)

Missing a source? [Check a saved receipt locally](https://github.com/hermes-labs-ai/supersearch/blob/main/SUPPORT.md).
For bugs, [open a public issue](https://github.com/hermes-labs-ai/supersearch/issues)
with a fictional example. Leave out private queries and raw receipts.

You can support SuperSearch maintenance through [Hermes Labs on GitHub Sponsors](https://github.com/sponsors/hermes-labs-ai).

SuperSearch has been selected for [Observer’s open-source program](https://use.observer/).
