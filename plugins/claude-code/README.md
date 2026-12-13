# SuperSearch

Compare public search results across code, community, web, and research providers in Claude Code. Each search reports which sources returned results, found no matches, or failed.

## Try it

Install from the Hermes Labs catalog in Claude Code with `/plugin install supersearch --marketplace hermes-labs-ai/plugins`.


With the SuperSearch skill enabled, ask Claude Code to “Use SuperSearch to find public documentation for Python’s tomllib and show which providers responded.” Review the source links before relying on a result.

The skill uses the local `supersearch` command or runs `hermes-supersearch==0.13.1` through `uvx`. You need shell and network access. The first run with uvx may download the package and its dependencies.

## Privacy

Selected providers receive your query and network metadata. Use public search terms only. Keep private context out of queries. The receipt coverage command reads saved results locally.

[Privacy and network details](https://github.com/hermes-labs-ai/supersearch/blob/v0.13.1/docs/PRIVACY-COST.md) · [Support](https://github.com/hermes-labs-ai/supersearch/issues) · [Apache 2.0 license](LICENSE)
