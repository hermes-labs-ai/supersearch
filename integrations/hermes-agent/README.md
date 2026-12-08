# SuperSearch Public Research for Hermes Agent

Use this skill to gather leads from public web search, Hacker News, and arXiv
and see which sources returned evidence. A batch keeps each query and its
source statuses in one JSON receipt. It suits research tasks that need to
surface provider failures or gaps before citing results.

After installing the plugin, open a new Hermes Agent session and run
`/supersearch-public` with a public question. The skill requires `uvx` and a
terminal that supports `env -u`, such as macOS or Linux. For a terminal
smoke test, run:

```sh
env -u GITHUB_TOKEN uvx --from hermes-supersearch==0.13.0 supersearch batch \
  'Python removed distutils' 'PEP 632 distutils deprecation' \
  --sources ddg,hn,arxiv --max-per-source 3 --deadline 12
```

## What runs

- The skill asks Hermes Agent to run a bounded terminal command. On first use,
  `uvx` may fetch the pinned Apache-2.0 SuperSearch CLI and its dependencies
  from PyPI or your configured Python index and cache them locally.
- Public query text goes to DDGS public web providers, the Hacker News Algolia
  API, and the public arXiv API. DDGS may read and write SuperSearch's local
  search cache. Keep private data out of query text.
- The invocation excludes credential-backed sources and removes
  `GITHUB_TOKEN` before launching the CLI. The skill stores no credentials.
  The package provides a skill only and ships no registered tools, hooks,
  MCP servers, background processes, or telemetry.

Developed by Hermes Labs, independent of Nous Research.
