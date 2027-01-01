# Releases and source archives

The Python distribution is `hermes-supersearch`. Its import package and CLI are
both `supersearch`; the license is Apache-2.0.

## Build and validate

Use a clean, committed checkout with Python 3.10+:

```bash
python -m pip install -e '.[test]' 'twine==7.0.0' 'ruff==0.15.14'
ruff check .
python -m pytest
python scripts/export_public_candidate.py --check
python scripts/export_public_candidate.py --destination ../supersearch-export
cd ../supersearch-export
uv build --build-constraints scripts/build-constraints.txt --require-hashes --no-create-gitignore
python -m twine check dist/*
python scripts/check_installed.py dist/*.whl dist/*.tar.gz
python -m venv .venv
.venv/bin/python -m pip install dist/*.whl
.venv/bin/supersearch search --help
.venv/bin/supersearch search --list-sources
```

The export destination must not already exist. On Windows, use
`.venv\Scripts\python` and `.venv\Scripts\supersearch` for the installed commands.
A live search additionally requires access to the selected sources; see
[privacy and cost](PRIVACY-COST.md) and [limitations](LIMITATIONS.md).

The installed check (Linux/macOS) creates two fresh virtual environments outside
the checkout, installs the wheel and sdist separately, and runs Python in isolated
mode with a clean environment and working directory. Installation may download
dependencies. The module and direct console `--version` checks run without the
socket guard and compare the result with installed package metadata.

With network access blocked, controlled search adapters exercise the real fan-out
and CLI. Both the console entry script and `python -m supersearch` must produce
schema-valid partial and unavailable receipts, preserve provenance, separate
stderr and return exits 0 and 3.

Each launcher replays one saved search from a file and a two-query batch from
stdin. The offline checks use the installed provider registry and compare every
field in the summaries. Giving a failed provider one hit in the second query
must produce exit 2, empty stdout and a generic error in both replay modes.

The schemas and explicit source resources come from the sdist. Two additional
controls temporarily break partial status and remove a module inside each
disposable installation. Both must fail before a restored installation passes.
Use `--report` to save the artifact hashes, import origins, receipts and
control outcomes. These checks do not measure live search availability or
relevance.

## Rebuild the offline kit

From a checkout matching the [reviewed ZIP digest](AGENT-INTEGRATION.md#verify-the-offline-kit),
choose a new destination and use Python 3.10+ with the standard library.

```sh
python3 -I -S scripts/build_offline.py offline-site
python3 -m pytest tests/test_portable_offline.py
```

Compare the digest in `offline-site/supersearch-offline.zip.sha256` with
the guide. The builder reuses both standalone builders and embeds the same
browser comparison code and recorded inputs in `START.html`. It stores
an explicit set of files with fixed timestamps, permissions and order.
Keep the archive inputs in LF format. After changing any input, review the
rebuilt files and update the guide's digest. The Pages build checks the
ZIP, verifies its extracted manifest and runs both commands.

## Rebuild the reading list command

Use the repository checkout at the commit matching the
[reading list digest](AGENT-INTEGRATION.md#automate-a-reading-list).
Choose a new directory. The build uses the Python standard library.
Running the download only requires Node.js.

```sh
python3 -I -S scripts/build_reading_list.py offline
node offline/reading-list.mjs --help
node --test tests/browser_compare.test.mjs tests/reading_list.test.mjs
```

The builder embeds the exact comparison script from `public-demo/compare.html`
in `scripts/reading_list_cli.mjs` and appends the license. Keep LF line endings.
After changing the shared logic, adapter or license, review the rebuilt bytes
and update the guide's pinned digest. The Pages build checks that digest and
replays the recorded SQLite example before deploying.

## Rebuild the portable comparison

From the same commit as the [pinned digest](AGENT-INTEGRATION.md#verify-the-portable-comparison),
choose a new directory and run the following with Python 3.10 or later.

```sh
python3 -I -S scripts/build_compare.py comparison
python3 -I -S comparison/compare.pyz product_evaluation/results/live-final/Q2.parallel.json product_evaluation/results/live-final/Q2.serial.json
```

Check `comparison/compare.pyz.sha256` against the guide. The builder stores
the original LF bytes of the example, receipt coverage module and license.
It uses fixed timestamps, permissions and member order, with no compression.
The empty initializer lets the example import the receipt checks without
loading search adapters. Tests compare the allowed provider names with
the registry and run the archive outside the checkout.

When changing a bundled file, rebuild and review the new digest before
updating the guide. The demo workflow builds the download, checks the
recorded arXiv loss and publishes the archive, checksum and both recordings
alongside the page. No PyPI installation is needed.

## Source selection

`scripts/public-files.txt` is the exact list of reviewed source-export files.
Add new source, documentation, test, or integration files explicitly. The
`--check` command rejects tracked files missing from the list and listed files
missing from the commit. CI and the tag-release workflow run this check.

The exporter reads committed bytes from Git HEAD, checks text for local paths,
and rejects symbolic links and binary files. It validates the complete selection
before creating the destination. Review file contents as well as the file list;
path checks do not detect every credential or machine-specific detail.

`PUBLIC-EXPORT-RECEIPT.json` records the source commit and each exported file's
SHA-256 hash. It is generated export metadata and is not included in the Python
wheel or source distribution.

`MANIFEST.in` selects documentation, examples, tests, integration files, and
[evaluation data](../product_evaluation/README.md) for the source distribution.
The wheel contains the Python package and standard distribution metadata.
Inspect both archives after changes to either source-selection list.

## Publishing

Release in this order. Replace `VERSION` with the new version.

1. Merge the release commit and wait for CI on `main`. Tag that commit as soon as it is green. From
   the merge until the release, the README names a version that nobody can install.
2. When `Publish to PyPI` is done, read the package back. Install it in a fresh environment, run one
   search, and check that this prints the ownership line from the README:

   ```bash
   curl -fsS https://pypi.org/pypi/hermes-supersearch/VERSION/json | grep -o 'mcp-name: io.github.hermes-labs-ai/supersearch'
   ```

3. Run `Publish Pi skill to npm`. When npm shows the version, change it in the
   [Oh My Pi instructions](AGENT-INTEGRATION.md#oh-my-pi), which must name a version that npm has.
4. Only after step 2, run [`Publish to the MCP Registry`](#mcp-registry).

The `Publish to PyPI` workflow builds and checks distributions for `v*` tags.
The tag version must match `pyproject.toml`. The workflow fixes Python and uv
versions and verifies the build backend wheels against `scripts/build-constraints.txt`.
It verifies the built wheel and sdist in clean installations, checks the
build's digest before attestation and publication, and publishes through the
repository's PyPI trusted publisher.

The release workflow run's `python-release-evidence` artifact contains the
SHA-256 checksums, the installed package report with dependency versions, and the hashed runtime
dependency resolutions with CycloneDX SBOMs. The resolutions describe Linux
CPython 3.10 under the lowest-compatible resolver strategy and Linux CPython
3.12 under the highest. Other platforms or versions can resolve different
dependencies. The release audit checks those two graphs against PyPI advisories.

After publication, download the exact PyPI artifact and verify its GitHub
runner build attestation. Check the publisher attestation separately using
the provenance link on the relevant PyPI file page. [PyPI provenance guide](https://docs.pypi.org/using-pypi/package-security/provenance/)

```bash
gh attestation verify downloaded-wheel.whl --repo hermes-labs-ai/supersearch
```

## MCP Registry

`server.json` describes the MCP server for the [official MCP Registry](https://registry.modelcontextprotocol.io).
A registry client runs `uvx --with 'hermes-supersearch[mcp]==VERSION' hermes-supersearch==VERSION mcp`. The
`--with` part adds the MCP extra, and the `hermes-supersearch` command exists because `uvx` looks for a
command with the package's name. The registry reads the `mcp-name` comment in the README on PyPI to
check that the package is ours.

After you have read the version and its `mcp-name` line back from PyPI, run the manual
`Publish to the MCP Registry` workflow from `main` with that version. It signs in with GitHub's OIDC token, so it needs no stored secret.

## Pi package

`package.json` describes the Pi package `@hermes-labs/supersearch-pi`. It ships
only `skills/supersearch/SKILL.md`; npm adds `README.md`, `LICENSE` and
`package.json`. It declares no scripts, executables or dependencies. Its
`pi-package` keyword makes a published release eligible for the
[Pi package gallery](https://pi.dev/packages). The version and description track
`pyproject.toml` and `plugin.json`. The plugin tests enforce this and, when npm is
installed, check the `npm pack --dry-run` file list. The manual `Publish Pi skill
to npm` workflow checks the archive against Git source, verifies its digest at
publication, and requests npm provenance through trusted publishing. Check the
published version's provenance details on the [npm package page](https://www.npmjs.com/package/@hermes-labs/supersearch-pi).

## 0.15.1 (2027-01-01)

- **An unknown option is refused, not ignored.** `supersearch "two words" --sources=github` searched everything
  and said nothing. The form without a command now names an option it does not know, searches nothing and exits 2. It
  prints the `supersearch search` command to run instead if that command keeps everything else you wrote. Check scripts that use this form with a stray option, because
  they worked before. This includes `-n 5` and `--format=table`, which printed JSON.
- **More words after the query are searched.** `supersearch "agent memory" python` dropped `python`. Text after `--`
  is always searched, even if it begins with a dash.
- **A receipt that cannot be used gets a reason.** `receipt-coverage` and `search --screen-receipt` say whether the
  file is missing, cannot be read, is not JSON or is not a valid receipt, and what is missing from it. They never print its
  contents. The first sentence and exit code 2 are unchanged, but the line is longer. Standard input that is not
  UTF-8 is now refused, as a file already was.
- Python callers of project_coverage still catch ValueError. Its message now identifies the invalid or missing field. For example, project_coverage({}) changed from ‘Expected a SuperSearch search v1 receipt’ to ‘it lacks schema_version, status, result_count, results, sources’. Avoid matching the previous wording.
- **`web` is another name for `ddg`.** The table prints `web (ddg)`, so `--sources web` now works, also in `batch`, in
  `--source`, in Python and in the MCP tool. Receipts still say `ddg`.

`compare.pyz` and `supersearch-offline.zip` contain the changed receipt check, so their checksums change.

## 0.15.0 (2027-01-01)

- **New: a table to read.** `supersearch search "your query" --format table` prints a line for each source
  with its status, its count and why it failed, then the title and link of each result, and last whether the search was complete. The README
  showed such a table before, but no command printed it. Control and invisible formatting characters are
  removed from text, and percent-encoded in links.
  [What it prints and leaves out](AGENT-INTEGRATION.md#cli-contract).

- **New: look up an error message in GitHub issues.** The source `github-issues` runs only when you name it in
  `--sources`. It is for error messages, not for general questions.
  [How often it helped, and what to remove from your text first](../README.md#install-and-search).
- **Saved receipts:** `receipt-coverage`, the comparison page and the downloads accept the new source name.
  Older receipts work as before. Version 0.14.0 and earlier, and older copies of the downloads, reject a
  receipt that contains `github-issues`.

JSON stays the default. Its content, the receipt format and the exit codes are unchanged.

## 0.14.0

Read [Before you upgrade](#before-you-upgrade) if a script uses the command, its exit codes or a copy of
the schema.

- **New: an optional MCP server.** `supersearch mcp` gives apps that cannot run shell
  commands, such as Claude Desktop, one read-only search tool. It needs the `[mcp]` extra
  and saves nothing on disk by default.
  [Set it up](AGENT-INTEGRATION.md#mcp-server).
- **New: the command also has the package's name.** `hermes-supersearch` starts the same program
  as `supersearch`, so `uvx hermes-supersearch search "your query"` works.
- **New: an optional check of result text.** `search --screen` and `--screen-receipt` run
  Little Canary on titles, links and snippets and withhold what it flags. It needs the `[screening]`
  extra. It is an extra advisory check that can miss hidden instructions and can flag harmless text.
  [How to use it](AGENT-INTEGRATION.md#screen-results-before-model-reuse).
- **New: coverage for a saved batch.** `supersearch receipt-coverage --batch batch.json` says
  which sources answered for each query, without searching again.
- **Fixed: credentials in error messages.** Earlier versions could include a GitHub token
  containing a line break or credentials from `SEARXNG_URL`, `OLLAMA_URL` or a proxy address in errors
  or saved output, so upgrade to 0.14.0 and replace any affected token, key or password if that output
  may have been saved or shared, including through CI or an agent.
- **Private GitHub repositories stay out.** Up to 0.13.2, `github` and `github_deep` could put
  private repositories in your own results if you had set a `GITHUB_TOKEN` that can read them,
  or stored a GitHub login in `~/.netrc`. This did not change repository
  permissions, but anyone who received the results could read the details they contained. It matters if you
  passed those results to a model or saved them. Now only repositories marked as public are
  returned, and no details of others are requested. `github_deep` reads issues and READMEs without a
  login and does not follow redirects. That is limited to 60 requests an hour, about ten
  searches. After that it says so.
- **Stored logins are not sent to fetched pages.** Page fetching for research, verification,
  `--deep` and `--raw`, and the Hugging Face scraper, no longer pick up a login from `~/.netrc`.
- **Four sources are marked unavailable:** `ssrn`, `opencorp`, `edgar` and `eurlex`. Their
  searches could not work. They now say why, send nothing and are `failed`. `eurlex` still lists
  five well-known laws, marked as a built-in list. The MCP tool offers none of the four, nor `searxng`.
  [What it takes to bring them back](LIMITATIONS.md). `--list-sources` has a new
  `unavailable` field.
- **Web searches say what each engine did.** The receipt lists each engine behind DDGS
  with its HTTP status. If there are too few results and an engine refused, failed or sent
  nothing readable, the source is `degraded`, names it and is not cached. If the engines answered but nothing
  could be read, it says "blocked or empty, cannot tell". The old message was always "No
  results found."
- **The receipt shows the query that was sent.** `query_sent` holds the exact text,
  including the shortened queries for Hacker News and GitHub. The shortening itself
  is unchanged.
- **Fewer false `completed` sources.** Every source must answer in the expected shape. An
  error message next to an empty list, or an empty list next to a match count above zero, is
  `failed`. If an empty answer comes with any other message, the source is `failed` and quotes
  it, because SuperSearch cannot tell a refusal from a remark. Next to results the message is
  only a note. Records that cannot be read are counted and reported. Captcha
  pages and their links are not results. A GitHub search
  that hit its time limit is `degraded`, or `failed` if it returned nothing.
- **Contradictory receipts are rejected.** `receipt-coverage` exits 2 if a failed source claims
  results, or if the counts do not fit the results.
- **Only usable links count.** A result without a full `http` or `https` address is dropped and
  no longer counted. If that happens to some of a source's results it is `degraded`, and to all of them `failed`.
- **A stalled web engine no longer costs the results of the others.** The web source returns what
  had arrived by the deadline.
- **`research` sends each opening query once.** It used to repeat the topic when it had few
  other queries. Contributed by [flaviomartil](https://github.com/flaviomartil).
- **Ties in a batch keep their order.** Results with the same score stay in the order they were first seen.
- **Cached results are marked** with `from_cache` and `cached_at`.
- **SuperSearch names itself** to the Hacker News, GitHub, arXiv and Semantic Scholar APIs
  instead of posing as a browser.
- **No second try as another browser.** Ecosia and Startpage are asked once. The
  internal `antidetect.request_with_retry` and `antidetect.THROTTLE_STATUS` are removed.
- **Two wrong EUR-Lex links are corrected.** The built-in list pointed to the wrong
  documents for GDPR and NIS2.

### Before you upgrade

**Exit codes of `supersearch search`.** The codes are the same, but some searches now end
with a different one.

| Exit | Meaning |
| --- | --- |
| 0 | `ok` or `partial` with results, or `no_results`: every source answered and none had a match |
| 2 | The request was wrong and nothing was searched |
| 3 | `unavailable`: no results, and at least one source failed |

Some searches that exited 0 with no results now exit 3, because their source had failed.
A script that treats 0 as "nothing found" should read `status`. Some searches that were
`ok` are now `partial`. They still exit 0.

**Mistyped commands exit 2.** `supersearch serach "foo"` and a bare `supersearch asyncio`
used to search for the first word. They now print a suggestion and search nothing. So does
a `--source` or `--scrape` without a value. Use `supersearch search asyncio` for one word.

**Python programs can take longer to exit.** If a web search is still running when your program
ends, Python now waits for it, which can take about ten seconds. Some versions of the DDGS library
crash otherwise. The `search` and `batch` commands do not wait.

**The old form searches the source it names, or nothing.** `supersearch "a query" --source=NAME`
used to send the query to the general web search if it did not know the name. That included
`searxng`, `lexology`, `github_deep` and the four unavailable sources. An unknown name now exits
2 and an unavailable source exits 3, each before anything is sent. The name also counts when
`--intelligence` is set.

**The schema keeps its version, `supersearch.search.v1`.** The new fields are optional, and
saved receipts stay valid and readable. A new version would have broken every known reader
that checks it: `receipt-coverage` and the comparison tools in 0.13.2 accept only this version.

The cost falls on programs that validate receipts against a copy of the schema file from
0.13.2 or earlier. That file allows no unknown fields, so **such a program rejects every new
receipt**, even though the version is the same. Replace the copy with the new file, which also
accepts old receipts. Or
[remove the four new fields first](ARCHITECTURE.md#result-and-source-provenance).

Code that matches the text "No results found." must change.

**Python code that imports `supersearch.sources_ext`:** `EurLexSource.search` returns `SearchResult`
objects, its `max_results` constructor argument is gone, and `CompanySignal` and `merge_signals` are
removed.

## 0.13.2

- The portable skill checks whether the local CLI supports
  `receipt-coverage` before inspecting a saved receipt. Its fallback uses
  the cached 0.13.2 CLI offline. If neither route works, the skill reports
  that coverage is unavailable.
- The experimental `github_comments` and `github_org` commands no longer use
  a local GitHub CLI login. Expect anonymous rate limits. The standard GitHub
  search source still uses `GITHUB_TOKEN` when set.

The receipt formats are unchanged. Update the skill as well as the CLI.
An older copy of the skill can still ask an incompatible CLI to run a command
it interprets as a public query.

## 0.13.1

- Raise minimum supported versions for HTTP and HTML parsing dependencies
  while retaining compatible version ranges and Python 3.10 support.
- Protect newly created DDGS caches and entries with owner-only permissions
  on POSIX, while retaining atomic writes and the existing cache format.
- Audit both ends of the resolved dependency range and report artifact hashes,
  build attestations, and runtime dependency evidence through the release workflow.

## 0.12.0 - 2026-12-05

- Export coverage from a saved search receipt with
  `supersearch receipt-coverage receipt.json`. The command runs offline and
  reports the overall status, deduplicated count, and each source's status
  and count. The export omits the query, result contents, diagnostics, and
  timestamps.
- Include the offline Jupyter evidence notebook in the source distribution.
  The Pydantic AI and known-item provenance examples are available in the
  repository.

The `supersearch.search.v1` input contract and Python 3.10 minimum remain
unchanged. To use the new command, install the release:

```sh
python -m pip install --upgrade 'hermes-supersearch==0.12.0' &&
  supersearch --help | grep -Fq 'supersearch receipt-coverage ' &&
  supersearch receipt-coverage receipt.json
```

## 0.11.1 - 2026-10-20

### Fixed

- Preserve connector failures, rate limits and invalid response envelopes in
  source status rather than returning a clean empty result. GitHubDeep keeps
  successful partial results while reporting failed issue/README requests, and
  no longer requests the unsupported `/contents/wiki` endpoint (#25).
- Prevent concurrent writes to the same cache key from sharing a temporary
  file, avoiding corrupted JSON and failed writes (#7).
- Handle root `--version` without starting a legacy positional search (#5).

### Packaging

- Include the portable agent plugin in the repository and source distribution,
  with a pinned receipt workflow (#8).
- Build distributions from an explicitly reviewed public source selection,
  checked in package CI and tag publishing (#16, #21, #22).

### Compatibility and upgrade

Python 3.10+ and the `supersearch.search.v1` receipt schema are unchanged.
Custom dict-based source adapters must return a list/tuple in `results`;
malformed envelopes now report errors. No live-source availability or search
quality improvement is claimed.

```sh
python -m pip install --upgrade 'hermes-supersearch==0.11.1'
supersearch --version
supersearch search --list-sources
```
