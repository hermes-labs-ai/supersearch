# Search papers and discussions in Dify

Run a public topic through SuperSearch and inspect the matches alongside the status of each source. The workflow needs Dify 1.20.0 or later and outbound HTTPS from the plugin runtime to `export.arxiv.org` and `hn.algolia.com`.

1. Install [SuperSearch 0.1.0 by roli-lpci](https://marketplace.dify.ai/plugin/roli-lpci/supersearch) in your Dify workspace.
2. Download [public-search.yml](https://raw.githubusercontent.com/hermes-labs-ai/supersearch/main/examples/dify/public-search.yml). In **Studio**, choose **Import DSL File**, select the downloaded YAML and create the workflow.
3. Open the workflow and run it with `transformer`. The search terms go to both arXiv and Algolia’s Hacker News search service. Use public keywords, up to 200 characters. The workflow runs without a model or API key.
4. Read `status` and `sources` before using `results`. Each source can contribute up to three hits. The result count reflects unique URLs, so it can be smaller than the sum of the source counts.

| Status | How to read the output |
| --- | --- |
| `ok` | Both searches completed and at least one match was found. |
| `partial` | Some matches are available. Check each source’s status to identify the gap. |
| `no_results` | Both searches completed with zero matches. |
| `unavailable` | No matches are available and at least one search had a problem. |

Results change over time. If a source repeatedly fails, check outbound access from the plugin runtime. Space runs at least three seconds apart across workers to respect arXiv’s rate limit.

[Plugin setup](../../integrations/dify/README.md) · [Privacy](../../integrations/dify/PRIVACY.md)
