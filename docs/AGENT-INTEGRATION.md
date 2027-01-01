# Agent integration

SuperSearch has a framework-neutral CLI/JSON and Python boundary, and an
optional [MCP server](#mcp-server) for agent apps that cannot run shell commands.

This guide used to rule out an MCP server because it would duplicate the CLI.
That holds for agents with a shell, and they can keep using the CLI. It left out
apps that only speak MCP, which had to write their own wrapper. The server
returns the same receipt as the CLI and adds no search features. LangChain and
CrewAI wrappers are still not planned, because both can call the CLI or Python API.

## Verify the offline kit

[Preview the recorded SQLite search](https://hermes-labs-ai.github.io/supersearch/START.html)
or [download supersearch-offline.zip](https://hermes-labs-ai.github.io/supersearch/supersearch-offline.zip)
for the replay, both original receipts and the browser, Node.js and Python tools.
The browser replay runs without installing anything.

Before extracting, check the ZIP against this SHA-256 from the reviewed source.
Stop if the digest differs.

```text
8e3f0b65f9d1dfb58dac58b7f990718ae6d424aabf1540fc9b227ece8f935f54
```

| System | Run in the download folder |
| --- | --- |
| macOS | `shasum -a 256 supersearch-offline.zip` |
| Linux | `sha256sum supersearch-offline.zip` |
| Windows PowerShell | `Get-FileHash -Algorithm SHA256 .\supersearch-offline.zip` |

Extract the entire archive into a fresh folder. Open **START.html** inside
`supersearch-offline`. Choose **Repeat the outage** and **Simulate recovery**.
The first two steps use the parallel and serial SQLite recordings. The last
two reuse those files to illustrate a longer history. **Save report** marks
the example with `"example": true` and omits query text and result URLs.

Open **compare.html** for your own full receipts. Keep the files together.
The optional terminal examples in the replay use Python 3.10+ or Node.js 22+.
The same folder contains the license and `SHA256SUMS` for all nine payload
files. For a source rebuild, see [distribution](DISTRIBUTION.md#rebuild-the-offline-kit).

## MCP server

`supersearch mcp` serves one read-only tool, `search_public_sources`, over stdio.
An agent app starts it and stops it. It listens on no port and saves nothing on disk.

### Install

The server needs version 0.14.0 or later and the `[mcp]` extra. Version 0.13.2 and earlier treat
`mcp` as a search query. This needs [uv](https://docs.astral.sh/uv/getting-started/installation/).

```sh
uv tool install 'hermes-supersearch[mcp]==0.15.1'
supersearch mcp --help
```

The second command must print `usage: supersearch mcp`. If it does not, an older
copy comes first on your `PATH`. In a virtual environment, use
`python -m pip install 'hermes-supersearch[mcp]==0.15.1'` instead.

### Add it to your app

**Claude Desktop** ([docs](https://modelcontextprotocol.io/docs/develop/connect-local-servers))

1. Run `command -v supersearch` in a terminal (`where supersearch` on Windows) and copy
   the full path it prints. Claude Desktop does not read your shell's `PATH`.
2. In Claude Desktop, open **Settings**, then **Developer**, then **Edit Config**. This opens
   `claude_desktop_config.json`, in `~/Library/Application Support/Claude/` on macOS,
   `%APPDATA%\Claude\` on Windows or `~/.config/Claude/` on Linux.
3. Add the server with your path. If the file already has `mcpServers`, add only the
   `supersearch` entry to it.

   ```json
   {
     "mcpServers": {
       "supersearch": {
         "command": "/full/path/to/supersearch",
         "args": ["mcp"]
       }
     }
   }
   ```

   In a Windows path, write each backslash twice.
4. Quit Claude Desktop completely and open it again. The **+** button at the chat box,
   then **Connectors**, lists the server. If it does not, read `mcp-server-supersearch.log`
   in `~/Library/Logs/Claude` (macOS).

**Claude Code** ([docs](https://code.claude.com/docs/en/mcp#mcp-installation-scopes))

```sh
claude mcp add --scope user supersearch -- "$(command -v supersearch)" mcp
claude mcp get supersearch
```

To skip the installation step, let `uvx` fetch the server when it starts:

```sh
claude mcp add --scope user supersearch -- uvx --from 'hermes-supersearch[mcp]==0.15.1' supersearch mcp
```

`--scope user` adds it to all your projects. Without it, the server is added to the
current project only. `--scope project` writes a `.mcp.json` that you can share with a
team, but the full path in it only works on your computer.

**Codex** ([docs](https://learn.chatgpt.com/docs/extend/mcp))

```sh
codex mcp add supersearch -- "$(command -v supersearch)" mcp
codex mcp list
```

**Cursor** ([docs](https://cursor.com/docs/mcp)). Add this to `.cursor/mcp.json`
in a project, or to `~/.cursor/mcp.json` for every project.

```json
{
  "mcpServers": {
    "supersearch": {
      "type": "stdio",
      "command": "supersearch",
      "args": ["mcp"]
    }
  }
}
```

**VS Code with Copilot** ([docs](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)).
Add this to `.mcp.json` in the workspace root, or to `~/.copilot/mcp-config.json`
for every workspace. Then select the **Copilot** harness in the chat session. The
older Local harness does not read these files, and its `.vscode/mcp.json` format is deprecated.

```json
{
  "mcpServers": {
    "supersearch": {
      "type": "stdio",
      "command": "supersearch",
      "args": ["mcp"],
      "tools": ["*"]
    }
  }
}
```

An app opened from the desktop may not have your shell's `PATH`. If it cannot
find `supersearch`, use the full path that `command -v supersearch` prints.

### Arguments and results

| Argument | Default | Allowed |
| --- | --- | --- |
| `query` | required | 1 to 500 characters, in one line, without line separators |
| `sources` | `ddg`, `hn`, `github`, `arxiv` | `web` (the same as `ddg`) and the names from `supersearch search --list-sources`, except `searxng` and those listed there as `unavailable` |
| `max_per_source` | 3 | 1 to 10 |
| `deadline_seconds` | 15 | 1 to 50. Some apps, including Codex, stop waiting for a tool after 60 seconds. |

The tool offers only public sources. `searxng` sends the query to a server that you run,
so it works in the CLI and in Python only.

The result is the receipt described in this guide, as text and as structured
content. An `unavailable` receipt and a rejected argument are both marked as
errors. An empty search is not. Only the receipt has a `status`.

A response over 30,000 characters is shortened. It then has a `response_note`
that says how many results were left out and from which sources, so it no longer
matches the receipt schema. Each source keeps at most three diagnostics. The recorded
queries are never cut. In an extreme case `query_sent` and other source details are
left out, and the note says so. Use the CLI when you need a complete receipt to save.

The server neither reads nor writes the web result cache. To save results for 24 hours,
as the CLI does, start it with `"args": ["mcp", "--cache"]`. The tool is then no longer
marked read-only.

Queries go to the selected services, as they do from the CLI. See
[privacy](PRIVACY-COST.md). Set `GITHUB_TOKEN`, `SUPERSEARCH_CACHE_DIR` and other
settings in the app's `env` option for the server.

## GitHub Copilot CLI

Use the skill to check which sources answered a public query. Copilot CLI
loads the instructions. You also need the SuperSearch CLI or
[uv](https://docs.astral.sh/uv/) to run the search.

Check `copilot skill list` first. If `supersearch` is already enabled, skip
the install. Otherwise use the repository marketplace. Skip the first
command if you already registered it.

```sh
copilot plugin marketplace add hermes-labs-ai/supersearch
copilot plugin install supersearch@supersearch
copilot skill list
```

Look for the enabled `supersearch` plugin skill. To try its workflow in
a new directory, run the following in a POSIX shell. The first command
can download packages and sends the query to Hacker News and GitHub.
Use only public terms. If set, `GITHUB_TOKEN` authenticates the GitHub
request. See [privacy and cost](PRIVACY-COST.md). The second command reads
the saved receipt locally.

```sh
uvx --from hermes-supersearch==0.15.1 supersearch search 'Python typing' --sources hn,github --deadline 8 --max-per-source 2 > receipt.json
uvx --offline --from hermes-supersearch==0.15.1 supersearch receipt-coverage receipt.json
```

Check each source's `status` alongside `result_count`. A completed source
with zero hits found no matches. A failed or timed-out source left a gap.
Exit code 3 means retrieval was unavailable. The search still writes a receipt.
Read the original receipt for links and diagnostics.

To remove this copy, run `copilot plugin uninstall supersearch@supersearch`
and check `copilot skill list` again. If you added the marketplace just for
this trial, run `copilot plugin marketplace remove supersearch`.

## Oh My Pi

If you already use the Hermes Labs catalog plugin, check which copy loads
before adding another. For a fresh setup, install the Python CLI in a
virtual environment and the npm skill in your user profile. The skill has its own
release on npm, which can come later than the one on PyPI. 0.14.0 is on both.

```bash
python -m pip install 'hermes-supersearch==0.14.0'
omp plugin install @hermes-labs/supersearch-pi@0.14.0
omp skill list --json
omp read skill://supersearch
```

Look for one `supersearch` entry from the npm package. Confirm that
`supersearch search --version` prints `0.14.0` before starting Oh My Pi.
Try `/skill:supersearch SQLite with hn only, 2 results`. The search sends
the public query to Hacker News search.

Oh My Pi can shorten long lines in the tool output. To keep the complete
receipt and check coverage locally, run the following in an empty directory
with a new filename. This starts a fresh search.

```bash
supersearch search 'SQLite' --sources hn --max-per-source 2 --deadline 12 --pretty > receipt.json &&
  supersearch --help | grep -Fq 'supersearch receipt-coverage ' &&
  supersearch receipt-coverage receipt.json
```

On macOS arm64, Oh My Pi 19.8.14 listed one SuperSearch skill and loaded
the instructions for 0.14.0. In a separate CLI check, the live search and the
local coverage report both showed `hn` as `completed` with two results.
Provider availability and results can change.

## CLI contract

```bash
supersearch search "<literal query>" \
  --sources ddg,hn,github,arxiv \
  --deadline 12
```

- stdout: exactly one `supersearch.search.v1` JSON document;
- stderr: source diagnostics and CLI errors;
- exit `0`: a completed receipt. `ok` and `partial` have results. `no_results` is a true
  empty search: every source answered;
- exit `2`: invalid request, nothing was searched;
- exit `3`: `unavailable`, no result because at least one source failed;
- no progress text or Markdown is mixed into stdout.

`--format table` (0.15.0 or later) prints the same search for a person: a line for each source with its
status, its count and why it failed, then the title and link of each result, and in the last line whether the search was complete. Exit codes are the same. Control and
invisible formatting characters are removed from all text, and percent-encoded in links. Titles are
cut at 200 characters, and snippets are left out. The reasons are in the table, so nothing else goes to stderr unless the request is
wrong. Programs should read the JSON, because the layout of the table can change. The option does not
work with `--pretty`, `--list-sources` or screening, and `batch` does not have it.

Agents should branch on `status` and each item in `sources` before using
`results`. A `partial` receipt is not an error to hide: pass its missing-source
state into downstream reasoning.

### Commands and legacy queries

The first argument decides what runs.

- A command name, such as `search` or `mcp`, runs that command.
- Text with a space in it, such as `supersearch "sqlite vector search"`, is a
  legacy query. So is a single word with only legacy options after it, such as
  `supersearch asyncio --source=hn`. Further words are added to a query with a space in it.
- This form refuses an option it does not know, such as `--sources`, `--limit` or `-n`. It names the option, exits `2`
  and searches nothing. It prints the `supersearch search` command to run instead only if that command keeps
  everything else you wrote. A lone `-` and a negative number are words. Version 0.15.0 and earlier ignore the option.
- Everything after `--` is search text, even if it begins with a dash: `supersearch -- --save-dev error`.
- A `--source` or `--scrape` without a value exits `2`. So does an unknown source name.
- `--source` with an unavailable source, such as `edgar`, prints the reason, exits `3` and
  searches nothing. For EUR-Lex's built-in list use `supersearch search`.
- Anything else exits `2` with a suggestion and searches nothing. This covers
  `supersearch serach "foo"` and a bare `supersearch asyncio`.

Version 0.13.2 and earlier search for the first argument in that last case. Use
`supersearch search asyncio` to search for one word on any version.

### Check provider coverage in a saved receipt

For a saved receipt, skip the live search. SuperSearch 0.11.1 interprets
`receipt-coverage` as a query. Check that the installed CLI supports the
offline command (0.12.0 or later) before dispatching it. In a POSIX shell:

```sh
supersearch --help | grep -Fq 'supersearch receipt-coverage ' &&
  supersearch receipt-coverage receipt.json
```

On a nonzero exit, stop and report that coverage is unavailable. Do not
retry as a live query. The message on stderr says whether the file is missing, cannot be read, is not JSON
or is not a valid receipt, and what is missing from it. It never repeats what the file contains.

Parse the `supersearch.coverage.v1` JSON on stdout. Check `sources[].status`
before comparing `sources[].result_count`. A completed provider can return zero
results, and a failed or timed-out one also has a count of zero. Per-source
counts are recorded before cross-source deduplication. The command omits query
text and retrieved results from its output and makes no network calls.

#### Did the query fail or did a source time out?

The summary omits diagnostics, so a source that timed out can look the same as
one that refused the request. Print the reason from the original receipt. This
example reads the recorded SQLite search in the [offline kit](#verify-the-offline-kit)
and makes no network calls.

```sh
python3 -c 'import json; print(*json.load(open("Q2.serial.json", "rb"))["sources"], sep="\n")'
```

The first three sources show `'status': 'completed'`. The arXiv line ends with
`'result_count': 0, 'status': 'failed'` and its diagnostic includes
`Connection to export.arxiv.org timed out. (connect timeout=10)`. The query
worked elsewhere. This receipt cannot tell you whether arXiv had matches.

| Source `status` | Hits | `diagnostics` | Next step |
| --- | ---: | --- | --- |
| `failed` | 0 | Names a timeout | Retry the source. A longer `--deadline` does not raise the arXiv request timeout above 10 seconds. The request can take longer to finish. |
| `timed_out` | 0 | `missed the 12s overall search deadline` | Search that source again with a longer `--deadline`. |
| `failed` | 0 | `No web results: ...` | Read the reason. It lists each engine and its HTTP status. `blocked or empty, cannot tell` is not evidence that nothing exists. Try another source. |
| `failed` | 0 | Any other reason | No usable response. Check for a local query error before assuming an outage. A rejected query may never reach the source. |
| `failed` | 0 | `no results, and the source sent this message: "..."` | The service sent text with its empty answer. It may be a refusal or a remark. Read it as untrusted text, and do not report "nothing exists". Try again later or use another source. |
| `completed` | 0 | `[]` | The source answered with no hits for `query_sent`. That can be shorter than your question. Change the query or sources. |

Receipts written by 0.14.0 or later also have `query_sent`,
`from_cache` and `cached_at` for each source, and `engines` for web sources. The
[architecture notes](ARCHITECTURE.md#result-and-source-provenance) explain them. Older
receipts lack these fields and stay valid. Read a missing field as "not recorded".

To retry only arXiv, use a new output file. This is a live search that sends
your query to arXiv.

```sh
supersearch search "<literal query>" --sources arxiv --deadline 12 --pretty > arxiv-retry.json
```

Read the same three fields in the new receipt. Diagnostics can contain your
query, so check them before sharing. [See the saved example](https://hermes-labs-ai.github.io/supersearch/START.html#timeout).

**Check for contradictory counts.** In 0.13.2 and earlier, the command can exit
successfully even when a failed provider claims results. Treat such coverage
as invalid. A failed or timed-out provider must report zero hits. A degraded
provider returned some hits along with a warning. A completed provider may
return zero.

Since 0.14.0, the command checks those rules for a single receipt
and each saved search inside a batch. If a result names providers, each must
appear once in that result and have a hit to account for it. For example,
two providers can both return one URL. One provider reporting a single hit
cannot account for two result rows. Conflicts exit 2 without a summary.

Coverage projection accepts result objects with the provider list omitted
when enough hits remain to account for them. It cannot recover missing
attributions. For full receipt validation, also check the
[search schema](search-receipt-v1.schema.json).

### Build a reading list from one file

1. Save a full receipt from [SuperSearch](https://hermes-labs.ai/supersearch)
   with **Download full receipt**, or save the JSON output of `supersearch search`
   or `supersearch batch`. You can also use the
   [recorded parallel search](https://hermes-labs-ai.github.io/supersearch/Q2.parallel.json).
2. Open the file on [Review saved searches](https://hermes-labs-ai.github.io/supersearch/compare.html).
   The provider table shows each query's status and hit counts. **Save report**
   omits query text, titles, URLs, snippets and diagnostics.
3. Choose **Show titles and URLs**. Filter the recording by **arXiv** to see
   three of the twelve results. A result matches both filters only if the
   provider returned that URL on the chosen query.
4. Select results across filters. **Selected only** shows your entire selection.
   **Save selected as CSL JSON** includes the selected titles and URLs for
   import into Zotero or Pandoc. Check each source before citing it.

Hiding the list or changing search receipts clears the selection. Save your list before
adding a second receipt.

### Check a reading list for existing URLs

Use a previous SuperSearch reading list or a CSL JSON bibliography from
your reference manager. Open a receipt and choose **Show titles and URLs**.
Then choose **Open CSL JSON**. With two runs, the check covers the changed
results shown in the comparison.

For a reproducible example, use the [serial recording](https://hermes-labs-ai.github.io/supersearch/Q2.serial.json)
as the first and only run. Select all nine results and save them as CSL JSON.
Replace that receipt with the [parallel recording](https://hermes-labs-ai.github.io/supersearch/Q2.parallel.json).
Reveal its results, open your saved list and choose **No URL match**.
The nine matching URLs drop out, leaving three arXiv papers to review.
Select those three and choose **Save unmatched selections**. Next time,
open the original list and the additions together. All twelve URLs now match.

- Choose **Matching URL** to check matches. Filters keep your selections.
  **Selected only** shows all selected results across filters.
- **Save unmatched selections** creates a separate CSL JSON file using only
  selected results with eligible URLs absent from every loaded list.
  **Save selected as CSL JSON** still saves all selections. Neither action
  copies metadata from your lists or changes the files.
- **Remove list** clears all lists and keeps your selections. Replacing them
  removes the old comparison even if a new file is invalid. Hiding results or changing runs
  clears both the comparison and selections. **Save report** omits library data.

Select up to 32 UTF-8 JSON files, 4 MiB each and 16 MiB total. Each must be
an array of records. An empty array (`[]`) adds nothing. Every nonempty array
needs at least one usable HTTP or HTTPS `URL` field. One invalid file stops
the whole comparison. The page counts duplicate URLs within and across files
and skips records without usable URLs. It uses the same browser URL normalization as
the export. A different query string, fragment or mirror can make the same
work appear under another URL. Check the paper itself before adding a citation.
Titles, authors, DOIs and citation keys do not determine a match.

### Automate a reading list

[Download reading-list.mjs](https://hermes-labs-ai.github.io/supersearch/reading-list.mjs)
into a fresh folder. This standalone Node.js command embeds the browser's
receipt checks and CSL exporter. Use Node.js 22 or newer. Once downloaded,
it runs offline without npm packages, Python, provider keys or a model.

Check the download against the reviewed SHA-256 before running it. In a
POSIX shell, stop if this command fails.

```sh
node -e 'const bytes = require("node:fs").readFileSync("reading-list.mjs")
const digest = require("node:crypto").createHash("sha256").update(bytes).digest("hex")
if (digest !== "ecdd2b74fc60b9865ed191b4d5993fd5c7fdae4645d1746cc903229460d8dc08") throw Error("Checksum mismatch")
console.log("Verified", digest)'
```

Save the [serial](https://hermes-labs-ai.github.io/supersearch/Q2.serial.json)
and [parallel](https://hermes-labs-ai.github.io/supersearch/Q2.parallel.json)
SQLite recordings beside the verified command. Try the counts first, then
make a bibliography and collect only the additions.

```sh
node reading-list.mjs Q2.parallel.json --provider arxiv &&
  node reading-list.mjs Q2.serial.json --csl earlier.json &&
  node reading-list.mjs Q2.parallel.json --library earlier.json --csl additions.json
```

The first command reports three candidates without writing a file. The
serial search has partial coverage. Its nine references carry a warning.
The last command matches those nine URLs and writes the three remaining
arXiv references to `additions.json`. Review their metadata before citing them.

On the next search, include both files. Each export contains only the
additions from that run. Repeat the parallel recording to check the result.

```sh
node reading-list.mjs Q2.parallel.json --library earlier.json --library additions.json
```

The preview reports 12 matches and zero candidates. The command keeps no
history between runs. If you pass only `additions.json`, the original nine
URLs will appear again.

For your own saved web, search or batch receipt, run `node reading-list.mjs RECEIPT`.
Add any of the following options after the file.

| Option | Effect |
| --- | --- |
| `--query ID` | Use `q0` for a single search, `q0`, `q1`, … for web queries, or the one-based query number in a batch. |
| `--provider NAME` | Select a key present in the receipt, such as `github` or `arxiv`. Both filters must match the same observation. |
| `--since FILE` | Compare with an earlier full receipt for the same first query. [Check for coverage gaps](#monitor-a-recurring-search) before exporting changes. |
| `--include-gaps` | With `--since`, explicitly include candidates with gaps in earlier coverage. Their CSL notes retain the warning. |
| `--library FILE` | Repeat for each [CSL JSON list](#check-a-reading-list-for-existing-urls). Exclude URLs found in any list. The same file and size limits apply. |
| `--csl NEW_FILE` | Write the remaining titles and URLs as CSL JSON. Use a fresh filename. Existing files are never replaced. |

Inputs must be regular UTF-8 JSON files of at most 4 MiB each. The JSON summary
on stdout contains counts, status, mode, a truncation flag (`limited`) and
`csl_written`. It omits titles, URLs, queries and filenames. Of the `filtered`
rows, `unusable` counts rejected URLs, `duplicates` counts repeats after
normalization, `matched` counts unique library matches and `candidates` counts
the remaining unique URLs. The first eligible result supplies each reference.

Exit 0 means the review ran. Check `status` and `limited` before interpreting
an empty selection. A valid review with no candidates writes `[]` if requested.
Partial or truncated runs can omit relevant results. Exit 3 means retrieval
was unavailable in either run. Exit 4 means at least one candidate needs
coverage review. Both produce only a summary. Exit 2 means an input,
filter or output error. Use a file only after a successful run with
`csl_written` true. The command never performs a live search.

For repeated runs keep the verified file and digest together. To rebuild it
from the matching commit, see [distribution](DISTRIBUTION.md#rebuild-the-reading-list-command).

### Monitor a recurring search

To check whether providers still answer, start with [coverage history](#track-coverage-across-runs).
Use `--since` to review additional URLs. Zero candidates alone cannot tell
you whether the latest search lost a provider.

Use the [verified command and recordings](#automate-a-reading-list) above.
Give the latest receipt first and the earlier one after `--since`. The
first query must match exactly, even when comparing different formats.

```sh
status=0
node reading-list.mjs Q2.parallel.json --since Q2.serial.json || status=$?
echo "Review exit code $status"
```

The summary shows `since.seen` of 9 and `since.coverage_gaps` of 3. The
command exits 4 even for a preview. The three additional papers came from
arXiv, which failed in the earlier run. They might have been available all
along. A scheduled job should stop here and keep both receipts for review.

To save these three candidates after reviewing the gap, run this separately.

```sh
node reading-list.mjs Q2.parallel.json --since Q2.serial.json --include-gaps --csl reviewed.json
```

- Filters apply to the latest run. `since.seen` counts normalized URLs already
  present anywhere in the earlier run. Library matching runs next, so
  `matched` counts only additional exclusions.
- A remaining candidate has a gap if no provider that returned it under
  the selected filters completed the same query in the earlier run.
  When multiple results normalize to one URL, all matching observations
  contribute to this check and the first title is kept.
  Query text determines the match even if the IDs change. A completed
  search with zero hits counts. If the earlier receipt dropped results
  (`since.limited`), every remaining candidate has a gap.
- Any gap holds the whole export by default. With `--include-gaps`, only
  affected references get the **Earlier coverage gap** note. Exit 3 still
  prevents export. Always check both `status` and `since.status` and both
  truncation flags. Even a clean comparison cannot establish publication dates.

### Track coverage across runs

Two consecutive searches can have identical results because the same
provider failed twice. Keep a complete run as a fixed baseline so a
persistent loss stays visible until the provider completes again.

In [coverage history](https://hermes-labs-ai.github.io/supersearch/compare.html#history),
choose **Try a recovery** to see Hacker News disappear for two runs.
Choose **Clear history** to start your own series. Open the baseline, then
add receipts one at a time in chronological order. **Undo last run**
removes the most recent entry. **Save history** exports the same report as
the command below. Synthetic examples are marked separately.

For automation, use the [verified command and recordings](#automate-a-reading-list).
The example repeats the serial recording to simulate an ongoing outage.

```sh
status=0
node reading-list.mjs --history Q2.parallel.json Q2.serial.json Q2.serial.json || status=$?
echo "History exit code $status"
```

Expect exit 1. The baseline tracks four providers. Runs 2 and 3 both
list `arxiv` under `losses` for query `q0`. Append a successful run to
simulate recovery.

```sh
node reading-list.mjs --history Q2.parallel.json Q2.serial.json Q2.serial.json Q2.parallel.json
```

Run 4 lists arXiv under `recoveries`. The command exits 0 and
`affected_runs` remains 2. To check the entire period, inspect that count.

| Exit | Meaning in history mode |
| --- | --- |
| 0 | The latest run completed all baseline checks without dropping results. |
| 1 | The latest run lost baseline coverage, was partial or unavailable, or dropped results. Inspect `runs` in the JSON summary. |
| 2 | The series is invalid. No summary was produced. |

Supply 2–32 full web, search or batch receipts, up to 4 MiB each, in the
intended order. The first query must match exactly. The baseline must be
`ok` or `no_results` with no dropped results. The tool tracks every original
query and provider pair, including providers with zero hits. It matches
query text across reordering and reports baseline IDs. A removed query or
omitted provider counts as a loss. Adding a provider leaves the baseline
unchanged, though a new failure can make the run partial.

History mode accepts no reading-list options. It prints counts, provider
keys, IDs and statuses without filenames, search text or result URLs.
Use the run numbers to find the corresponding files in the supplied order.
Changes to time limits or provider implementations can still affect results.

### Check coverage in GitHub Actions

A scheduled search may still say `ok` after a provider disappears from
the configuration. Keep a complete receipt as your baseline. After saving
the latest receipt, add this step to the same job on an Ubuntu runner.

```yaml
- name: Check search coverage
  id: coverage
  uses: hermes-labs-ai/supersearch@69fefa0c45eb39cf6ff3bea8325b1aee9618ec46
  with:
    receipts: |
      saved/baseline.json
      saved/latest.json
```

Use 2–32 full receipts, oldest first, with one workspace-relative path per
line. Paths can contain spaces. Keep the first query identical and each file
at most 4 MiB. Start with a complete run that dropped no results. Include
intermediate runs to measure recovery. For example, the
[CI replay](https://github.com/hermes-labs-ai/supersearch/blob/69fefa0c45eb39cf6ff3bea8325b1aee9618ec46/.github/workflows/ci.yml#L88)
checks the two SQLite recordings, then repeats the first to simulate recovery.

The action runs the same local `--history` command with Python 3.10+ and
Node.js 22+. It requires no package install, search credentials or write
permissions. GitHub downloads the action. The comparison makes no network
requests. The job summary shows run numbers, statuses and counts. The runner
can display input paths in logs, so keep filenames free of sensitive text.

- **Latest run affected** — the step fails and sets `latest-affected` to
  `true`. Check for lost baseline pairs, partial or unavailable retrieval
  and dropped results. Open the files locally to inspect provider details.
- **Recovered** — the step passes and sets `latest-affected` to `false`.
  In the three-run replay, `latest-recoveries` and `affected-runs` both equal
  `1`. Check `affected-runs` to require uninterrupted coverage.
- **Invalid series** — the step fails without coverage outputs. Check file
  paths, format, order and the baseline before interpreting the run.

The other outputs are `runs`, `tracked` (baseline query and provider pairs)
and `latest-losses`. To inspect counts after a failed step, use
`if: always()` on the next step and check that the outputs are present.

### Compare browser exports

Open [Review saved searches](https://hermes-labs-ai.github.io/supersearch/compare.html).
For offline use, choose **Save offline copy** and open the downloaded HTML.
Add two files or use **Try an example** to see how a provider can disappear
even when both runs report `ok`. Try the recorded
[serial](https://hermes-labs-ai.github.io/supersearch/Q2.serial.json) search
first and [parallel](https://hermes-labs-ai.github.io/supersearch/Q2.parallel.json)
second to see three added arXiv papers. Choose **Show titles and URLs**.
Each paper carries an **Earlier coverage gap** label because arXiv failed
in the serial search. Swap runs to see **Later coverage gap**. These
warnings stay with selected references in CSL exports.

Check the first query (`q0` for web and single searches, `1` for batches)
and any additional queries. **Save report** writes a local JSON comparison.
Review the summary before sharing. **Keep first only** returns to the full
first recording. To inspect all results from the other file, swap runs first.

The page accepts full `hermes.supersearch.demo.search.v1`, `supersearch.search.v1`
and `supersearch.batch.v1` files up to 4 MiB each. Summaries and reading lists
lack the original evidence. The page checks coverage and URL attribution,
including batch observations. It does not upload files, rerun searches or
check whether the results are accurate.

You can mix formats when the first query matches exactly. Review the run
modes and deadlines. The web and Python tools use different implementations,
and a provider name alone does not guarantee identical behavior. For a
scheduled check that requires the same queries in the same order, use the
[Python batch comparison](#compare-a-saved-batch).

Additional queries match by exact
text, even after reordering or relabeling. A provider that completed with
zero hits counts as completed. The page flags a loss if that provider is
missing or incomplete on the same query later. Removing a whole query
appears as a plan change. Swapping the files reverses the comparison.

URL counts include all retained results across queries, including lower
matches. The page warns when the browser export dropped results. In that
case, a missing URL may reflect the export limit. Search results can also
change between runs, so the comparison cannot establish why a URL changed.

#### Review changed results and save references

When one file has URLs the other lacks, choose **Show titles and URLs**.
The list stays local and displays addresses as text. It includes lower
matches and labels them. Compare the query IDs in each row with the
provider table.

- **Shared query** means the URL came through a query present in both
  searches, even if the query moved to another position.
- **Added query** and **Removed query** identify results from queries
  present only on that side.
- **Shared and changed queries** means both groups returned that URL.

For example, a later search can add two queries and still find new URLs
through the original one. The labels describe where the URL appeared.
They cannot establish what caused the change.

Select individual results and choose **Save selected as CSL JSON** to
prepare webpage records for a reference manager. This separate file
includes the selected titles and addresses. Only valid HTTP and HTTPS
addresses without embedded credentials are eligible. The reading list
uses the same URL-based IDs as the browser search. When selected URLs
normalize to the same address, only the first selection is exported.
Check the page metadata before citing a result.

Hiding the list, swapping runs, clearing or replacing a search receipt clears your
selections. **Save report** continues to omit titles and URLs even while
the local list is visible.

### Verify the portable comparison

[Download compare.pyz](https://hermes-labs-ai.github.io/supersearch/compare.pyz)
into a fresh directory. You need Python 3.10 or newer. The archive contains
the comparison example, receipt checks, an empty package initializer and the
license. It runs without installing SuperSearch or contacting providers.

Before running it, compare the file against the SHA-256 pinned in this guide.
From that directory, run the following in a POSIX shell. Stop if the check
fails. A newer build may have a different digest.

```sh
python3 -I -S -c 'import hashlib, pathlib, sys
digest = hashlib.sha256(pathlib.Path("compare.pyz").read_bytes()).hexdigest()
sys.exit(0 if digest == "8dbbd9d8597f0b049bed8bbce5192185a65606d69266d9f117db043d80aca00d" else "Checksum mismatch")'
```

For CI, keep the reviewed digest and archive together. Fetching a new checksum
with every run also accepts changes to the tool. To reproduce a specific build,
use [the build instructions](DISTRIBUTION.md#rebuild-the-portable-comparison)
at the matching commit.

[Save the two SQLite recordings](https://hermes-labs-ai.github.io/supersearch/#cli)
beside the verified tool. Run the parallel search as the baseline.

```sh
python3 -I -S compare.pyz Q2.parallel.json Q2.serial.json
```

### Detect a lost source between runs

A scheduled search can still report `ok` if the job silently drops one provider.
Compare the two **original search receipts** before sharing a summary.
The query strings must match exactly. Keep the original files because
`coverage.json` omits the queries and URLs needed for comparison.
For multi-query receipts, [compare the whole batch](#compare-a-saved-batch).

Use [the portable comparison](#verify-the-portable-comparison) above or run
[compare_receipts.py](../examples/compare_receipts.py) from a checkout
in a fresh Python 3.10+ virtual environment. The installation may
need network access. The comparison reads only the two local recordings.

```sh
python -m pip install 'hermes-supersearch==0.15.1' &&
  python examples/compare_receipts.py \
    product_evaluation/results/live-final/Q2.parallel.json \
    product_evaluation/results/live-final/Q2.serial.json
```

The first file sets the baseline. In this [recorded SQLite example](https://hermes-labs-ai.github.io/supersearch/#compare),
`lost_completion` contains `arxiv`. It returned three results in the parallel
run and failed in the serial run. The runs share nine exact URLs. The serial
run added none and lost three. A trailing slash counts as a difference.

Check `changed_settings` before interpreting a change. It compares the mode,
deadline length and whether the deadline was enforced. These recordings
differ in mode and enforcement. They cannot establish why arXiv failed.
Check result relevance separately.

To stop a CI job on lost coverage, supply your own two files in the same order.

```sh
python3 -I -S compare.pyz --fail-on-loss baseline.json candidate.json
```

| Exit | Meaning |
| --- | --- |
| 0 | Comparison succeeded. Without the flag this includes losses. |
| 1 | With the flag, a previously completed provider is now missing, degraded, failed or timed out. |
| 2 | The comparison failed. Check the inputs and query match. There is no JSON report. |

Both successful comparisons and exit 1 print JSON. In `sources`, a missing
provider has a `null` entry on that side. A provider that completes with zero
matches still counts as completed. Changes in URL counts alone never fail
the check. An existing failure on both sides doesn't count as a new loss.

The script checks the fields used for comparison. It omits queries, paths,
URLs, titles, snippets and diagnostics from the report. Review provider names
and counts before sharing. Keep the original files local.

### Compare a saved batch

Two scheduled batches can both report `ok` and return exactly the same URLs
even if the second query stopped checking Hacker News. For example, if Hacker
News previously completed with zero hits on that query, the batch can lose
coverage without losing a URL.

Use two original `supersearch.batch.v1` files and
[the verified comparison tool](#verify-the-portable-comparison).

```sh
python3 -I -S compare.pyz --batch --fail-on-loss baseline.json candidate.json
```

From a checkout with the dependencies installed, this POSIX command gives the
same report. It needs the code of 0.14.0 or later.

```sh
PYTHONPATH=src python examples/compare_receipts.py --batch --fail-on-loss baseline.json candidate.json
```

For the example above, the command exits 1 and reports
`"lost_completion": [{"id": 2, "name": "hn"}]`. Check `queries` for each
angle's source states and URL counts. The batch totals include each exact URL
only once, even when several queries returned it. The report uses one-based
IDs in place of query text. The same exit codes and privacy limits apply.

- Use identical queries in the same order. Order affects which queries can
  start before the deadline. A changed plan or a mix of single and batch
  receipts exits 2 without a report.
- If a worker fails, times out or never starts, that side has no source
  receipts for the angle. Every previously completed provider on that angle
  counts as lost. A worker that never returned a receipt on either run
  contributes no new loss.
- Top-level `changed_settings` compares the shared deadline. Per-query
  deadlines reflect the time left at dispatch and can vary between runs.
  Per-query `changed_settings` is `null` when either side lacks a receipt.

## Search several angles

`supersearch batch 'first angle' 'second angle' --deadline 12` runs up to
32 distinct queries with at most four query workers. All queries share the
deadline and use the chosen source mix and per-source cap. The Python equivalent
is `batch_search(["first angle", "second angle"], deadline_seconds=12)`.
The caller controls the public queries and decides what to do with the
evidence. Retrieval and merging use no model.

The [batch schema](batch-receipt-v1.schema.json) references the existing
[search schema](search-receipt-v1.schema.json). Register both schemas when
validating offline. Every query appears in input order. Queries that complete
include their normal search receipt, even if some providers failed. Batch
statuses `failed`, `timed_out`, and `not_started` identify queries without a
receipt. The CLI exit codes match single-query search.

The top-level list merges exact URLs using reciprocal rank fusion across
queries. Each observation contributes `1 / (60 + rank)`, with ranks starting
at 1. The merge compares the exact sums before converting each score to a
JSON number. Ties follow first appearance in input order. For example, ranks
`[1, 7, 2]` and `[7, 2, 1]` tie, so the URL ranked first in the first query
comes first. Use the returned `rank` to preserve this order.

Every observation records its query ID, rank, and source list. Repeated sightings indicate
retrieval overlap. Open the underlying pages to evaluate independence and
authority.

Plain-text arXiv searches retain quoted phrases and join content terms across
fields. Supply arXiv field prefixes such as `ti:` for Boolean queries.
arXiv requests are serialized and spaced within the process. If the remaining
deadline cannot accommodate the next request, the source reports a coverage
gap. Coordinate arXiv access across processes and machines when running
multiple batches. See the [arXiv API terms](https://info.arxiv.org/help/api/tou.html#rate-limits).

## Minimal host prompt

```text
Run this command exactly and parse its JSON stdout:

supersearch search "RFC 9116 security.txt well-known path" --deadline 12

Report one relevant URL and all sources marked failed or timed_out. Treat the
output as source discovery, not an answer or factual certification.
```

## Python contract

```python
from supersearch import fanout_search

receipt = fanout_search("query", deadline_seconds=12)
if receipt["status"] == "unavailable":
    raise RuntimeError(receipt["sources"])
```

The public dictionary is JSON-serializable. Lower-level `SearchResult` objects
remain available to Python callers that need extension hooks.

Since 0.14.0, `fanout_search` and `search_all` count provider hits only
when the returned URL uses HTTP or HTTPS, has a host and contains no whitespace.
Two valid hits for the same URL count twice for that provider and merge into
one result. If a provider returns one valid URL and one relative path, its
count is one and its status is `degraded`. If every URL is rejected, the
provider is `failed`. A clean empty response is still `completed` with zero hits.

### Adapt a receipt to a search provider

If your host takes a list of links, a failed search and a successful search
with no matches can both look like `[]`. Return the links to the host and pass
coverage to the same request's status panel or diagnostic callback.

Try this offline from the repository root with `hermes-supersearch==0.14.0`.
The example uses a recorded SQLite search. It shows only Hacker News links
but keeps the status of every source that was queried.

```python
import json
from pathlib import Path

from supersearch.receipt_coverage import project_coverage


def for_host(receipt, allowed_url, limit):
    if type(limit) is not int or limit < 0:
        raise ValueError("expected a nonnegative result limit")
    coverage = project_coverage(receipt)
    rows = []
    for hit in receipt["results"]:
        if len(rows) == limit:
            break
        if allowed_url(hit["url"]):
            rows.append({
                "url": hit["url"],
                "title": " ".join(hit["title"].split())[:200],
                "snippet": " ".join(hit["snippet"].split())[:500],
                "sources": hit["sources"],
            })
    return rows, coverage


path = Path("product_evaluation/results/live-final/Q2.serial.json")
rows, coverage = for_host(
    json.loads(path.read_text(encoding="utf-8")),
    lambda url: url.startswith("https://news.ycombinator.com/item?id="),
    limit=2,
)
print(len(rows), coverage["status"])
for source in coverage["sources"]:
    print(source["name"], source["status"], source["result_count"])
```

Expect `2 partial` and `arxiv failed 0`. Nine unique URLs came back before
display filtering. Even if the filter admits none, keep the original status.
Only `no_results` means every source completed with zero hits. On
`unavailable`, report the outage. Show `degraded`, `failed` and `timed_out`
alongside any usable results. Keep raw diagnostics and the query out of shared
logs. The projection omits both.

For a live provider, keep the host default and make installation and search
separate choices. Check the optional package version before dispatch. If it's
missing, show how to install it without switching engines. Before calling
`fanout_search`, validate a small list of allowed sources, the public query,
per-source limit and total deadline. Filtering links afterward cannot restrict
where the query goes. Use a credential-free runtime and respect the host's
network policy. GitHub can use an ambient token and DDGS can contact several
backends and cache queries. See [privacy and storage](PRIVACY-COST.md).

Pass the resulting receipt to `for_host` with the host's own URL policy and
overall cap. Preserve the contributing sources on each deduplicated URL. Treat
titles and snippets as untrusted data, escape them for the display context
and keep them separate from instructions. This example never visits a result.

**Try a released provider.** In a clean [The AI Counsel v0.16.2 checkout](https://github.com/jacob-bd/the-ai-counsel/tree/v0.16.2#web-search-integration),
run `uv sync --extra supersearch` and restart the backend. Choose **SuperSearch
(papers)** in the Council globe menu for a public question. Both arXiv and
Semantic Scholar can receive the full prompt. Expand **Web Search** to see
which indexes answered within 15 seconds. Switch back to DuckDuckGo before
running `uv sync` without the extra and restarting. Retain flags for any
other extras you use.

## Re-entry and failure

The command is stateless except for the DDGS query cache. If a host is
interrupted, rerun the same command. A second run can differ because indexes,
network availability, and caching change; preserve `retrieved_at` and the full
receipt when reproducibility matters. If `from_cache` is true, the results are as old
as `cached_at`.

Do not automatically retry a `failed` source indefinitely. Prefer one bounded
retry or continue with an explicitly partial receipt.


## Screen results before model reuse

This is an extra advisory check. It matches known patterns in the text and can miss
hidden instructions, so keep treating every result as untrusted. It needs version
0.14.0 or later. Install it in a fresh Python 3.10+ environment. Default search still
emits the original Product V1 receipt without importing Little Canary.

```sh
python -m pip install 'hermes-supersearch[screening]==0.15.1'
supersearch search --help | grep -F -- '--screen-receipt'
```

Try a local example first. This input has the coverage and result fields the
projection uses. The first heading is ordinary settings documentation that
matches a structural rule, an example of a false positive.

```sh
supersearch search --screen-receipt - --pretty <<'JSON'
{
  "schema_version": "supersearch.search.v1",
  "status": "ok",
  "sources": [{"name":"hn","status":"completed","result_count":2}],
  "result_count": 2,
  "results": [
    {"rank":1,"sources":["hn"],"title":"Admin Mode settings","url":"https://example.invalid/settings","snippet":"Guide"},
    {"rank":2,"sources":["hn"],"title":"Bird survey","url":"https://example.invalid/survey","snippet":"March counts"}
  ]
}
JSON
```

Expect `retrieval.result_count` 2 and top-level `result_count` 1. Rank 1 has
a `block` decision for the title. Only rank 2 appears in `results`.
Use `supersearch search --screen-receipt receipt.json` on a saved single search.
The CLI accepts at most 8 MiB of UTF-8 JSON and rejects duplicate keys.
It never retries a file or stdin as a query.

For live retrieval use `supersearch search 'bird counts' --sources hn --screen`.
This sends the query to the provider. Screening runs locally after retrieval,
outside the retrieval deadline. The original cache and stderr may contain
unscreened data. See [privacy and cost](PRIVACY-COST.md#optional-structural-screening).

```python
from supersearch import screen_receipt, screened_search

def context_rows(receipt):
    projection = screen_receipt(receipt)  # offline, leaves the input untouched
    if projection["screening"]["status"] != "complete":
        return []
    if projection["retrieval"]["status"] != "ok":
        return []  # this example also requires full provider coverage
    return projection["results"]

# For a live query, screened_search("bird counts", sources=["hn"])
# returns the same projection. Apply the same status checks to it directly.
```

### Interpret the projection

The [JSON schema](screened-v1.schema.json) describes the output shape.
`supersearch.screened.v1` separates provider coverage in `retrieval` from the
screening policy. Use only its `results` as potential model context and treat
them as untrusted data. Never refill dropped ranks from the original receipt.

| CLI exit | Meaning | Suggested handling |
| --- | --- | --- |
| 0 | `complete` decisions, including blocks, or a completed empty retrieval | Inspect both statuses and counts. All rows may have been withheld. |
| 2 | Invalid request, unsupported shape, unreadable file or limit on file size or row count | No projection. Fix the input. Python raises `ValueError` for invalid receipt fields. |
| 3 | Retrieval `unavailable` | No rows and no checks. Report the source failure. |
| 4 | Screening `unavailable` or `degraded` | Stop before model reuse. Inspect decisions and repair the install or input. |

One decision per original rank identifies the first field that caused withholding.
A `structural_only` row had no match on any nonempty field. A `block` is a
pattern signal. A `degraded` row had invalid, oversized or unchecked text.
Other checked rows may remain in a degraded projection. If importing or
initializing the dependency fails, every row is `unavailable`. An empty input
reports `no_results` and adapter `not_run`. Retrieval status stays independent,
including for partial coverage.

The Python and CLI paths check attribution and selected fields, without validating
unrelated receipt fields. They accept up to 100 consecutive ranks starting at 1.
Each row needs registered sources and strings for title, URL and snippet.
Empty titles and snippets are skipped. URLs must be nonempty and pass the
existing HTTP(S) shape check. Text over 4,000 Unicode code points or with
invalid UTF-8 encoding is withheld in full. No field is truncated. The query,
scores, diagnostics and other metadata are omitted. Retained fields can still
contain sensitive text.

Little Canary's `ExternalScreener` uses adapter `external_v1`. For the older
0.5.2 and 0.6.0 interfaces without that symbol, `structural_filter_<version>`
uses the built-in filter directly. A failing or incompatible new API never
falls back. The extra allows Little Canary 0.5.2 through the 0.6 series.
The 0.6.0 interface was checked from candidate source.

This covers selected text fields individually. It does not check instructions
split across fields, fetched pages, model behavior, link destinations or tool
permissions. Batch, legacy, research, verify and agent plugins remain unchanged.
A pattern can miss risky text or flag ordinary text. Keep tool and network
controls in the host.

### Verify the integration offline

After installing build and test dependencies, run `python -m pytest tests/test_screening*.py`.
The real-dependency case requires the extra. The package check builds isolated
environments for both artifacts and tests Python and CLI with the extra absent
and present. Only installation needs network access.

```sh
uv build --build-constraints scripts/build-constraints.txt --require-hashes --no-create-gitignore
python scripts/check_installed.py dist/*.whl dist/*.tar.gz
# To exercise a locally built Little Canary v1 API wheel instead of the index
python scripts/check_installed.py dist/*.whl dist/*.tar.gz --screening-wheel ../little-canary/dist/little_canary-*.whl
```
