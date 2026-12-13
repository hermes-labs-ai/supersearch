# SuperSearch

Compare public search results across code, community, web, and research providers in Claude Code. Each search reports which sources returned results, found no matches, or failed.

## Try it

Install [hermes-supersearch 0.13.1](https://pypi.org/project/hermes-supersearch/0.13.1/) in your local Python environment. In the shell used by Claude Code, run `supersearch search --version` and confirm it reports 0.13.1 or a newer stable release. The plugin uses the installed CLI and never installs packages. Public lookups require network access. Summarizing a saved receipt works offline.

With the SuperSearch skill enabled, ask Claude Code to “Use SuperSearch to find public documentation for Python’s tomllib and show which providers responded.” Review the source links before relying on a result.

## Privacy

By default, the CLI sends queries to DDGS web search backends, Hacker News via Algolia, GitHub, and arXiv. Selecting other sources can send the same data to Semantic Scholar, Twitter/X, a configured SearXNG instance, Marginalia, Wiby, Qwant, Ecosia, Startpage, EUR-Lex, Lexology, SSRN, OpenCorporates, or SEC EDGAR. Providers receive the literal query and network metadata and apply their own retention policies.

Public results can contain names or other personal information. Saved receipts and the DDGS cache can retain queries and results locally. The default 24-hour cache reuse window does not delete files. Hermes Labs runs no SuperSearch telemetry or hosted logging service. Use public search terms only. Keep private context out of queries. The receipt coverage command reads saved results locally.

[Privacy and network details](https://github.com/hermes-labs-ai/supersearch/blob/v0.13.1/docs/PRIVACY-COST.md) · [Support](https://github.com/hermes-labs-ai/supersearch/issues) · [Apache 2.0 license](LICENSE)
