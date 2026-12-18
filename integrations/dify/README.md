# SuperSearch for Dify

Find a paper and the discussion around its topic in one workflow step.
SuperSearch queries arXiv and Hacker News in parallel under one eight-second
deadline, deduplicates URLs and reports which searches completed.

## Setup and usage

1. In Dify 1.20.0 or newer, install the SuperSearch plugin. For a local build,
   run `dify plugin package integrations/dify -o supersearch.difypkg` from
   the source repository with the Dify Plugin CLI. Use **Plugins → Install
   Plugin → Local Package** where your workspace permits local packages.
2. Allow outbound HTTPS to `export.arxiv.org` (arXiv API) and
   `hn.algolia.com` (Algolia Hacker News Search API). No credentials,
   API keys or model configuration are required.
3. Add **SuperSearch → Search papers and discussions** to a workflow. Map
   **Public search terms** to a short topic approved for sharing with both
   services. Try `transformer`. Avoid personal or confidential data.
4. Connect **status** to an If/Else node. Send **ok** to a results view.
   For **partial**, show the available matches with a coverage warning.
   **no_results** means the sources returned no matches. **unavailable**
   means a source had a problem and there are no matches to show.
   Route tool errors separately, including blank input and input longer
   than 200 characters.

Use **result_count** for the number of unique hits. **results** contains
up to three hits per source with rank, title, URL, snippet, sources and
score. Treat retrieved content as untrusted data. Check links before
using them as evidence. The tool does not visit the returned links.

**sources** gives the name (`arxiv` or `hn`), status and pre-deduplication
result count for each source. Exact matches and availability vary. Use
short keywords because each provider formats the query differently.
Space calls at least three seconds apart across workers to respect arXiv
limits. SuperSearch coordinates requests within a single process only.

## Development

From the repository root, use a fresh Python 3.12 environment and run
`python -m pip install -r integrations/dify/requirements.txt` followed by
`python integrations/test_dify.py` for offline SDK tests.

[Source repository](https://github.com/hermes-labs-ai/supersearch) ·
[Privacy](PRIVACY.md) · Contact roli@hermes-labs.ai
