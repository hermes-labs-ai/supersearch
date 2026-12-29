# SuperSearch Public Research for Hermes Agent

Use this skill to gather leads from public web search, Hacker News, and arXiv
and see which sources returned evidence. A batch keeps each query and its
source statuses in one JSON receipt. It suits research tasks that need to
surface provider failures or gaps before citing results.

## Install and try a public question

On macOS or Linux, use a terminal with `uvx` and `env -u`. The
[Hermes Agent v1.1.2 catalog](https://github.com/NousResearch/hermes-agent/blob/v1.1.2/plugin-catalog/supersearch-public.yaml)
pins [revision `8b712ec`](https://github.com/hermes-labs-ai/supersearch/blob/8b712ece39dfcec916d5d4ccedd7fef5b544241d/integrations/hermes-agent/skills/supersearch-public/SKILL.md),
which runs SuperSearch 0.13.1. Other catalogs can pin a different revision.

```sh
hermes plugins install supersearch-public --enable
hermes plugins list
```

If the list shows the plugin as disabled, run
`hermes plugins enable supersearch-public`. Open a new Hermes Agent CLI session.
Use the full command to select this plugin even when a local skill has the
same name.

```text
/supersearch-public:supersearch-public When did Python remove distutils? Report which sources answered.
```

Check the source statuses before following a lead. A failed request leaves a
gap even if another source returned results.

[Try “Python removed distutils” in SuperSearch](https://hermes-labs.ai/supersearch#q=Python%20removed%20distutils).
Review the query before running it. The hosted search
sends it through the Hermes Labs server and can use different sources.

## Compare with the CLI

This example uses the same version as the [skill in this checkout](https://github.com/hermes-labs-ai/supersearch/blob/main/integrations/hermes-agent/skills/supersearch-public/SKILL.md).
To match the Hermes Agent v1.1.2 catalog, change the version below to `0.13.1`.

```sh
env -u GITHUB_TOKEN uvx --from hermes-supersearch==0.13.2 supersearch batch \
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
