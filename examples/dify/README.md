# Search papers and discussions in Dify

Run a public topic through SuperSearch and inspect the matches alongside the status of each source. The workflow needs Dify 1.20.0 or later and outbound HTTPS from the plugin runtime to `export.arxiv.org` and `hn.algolia.com`.

1. In Dify Cloud, open **Integrations → Tools → Tool Plugin** and search for `SuperSearch`. Under **More from Marketplace**, select **Install** for [SuperSearch by roli-lpci](https://marketplace.dify.ai/plugin/roli-lpci/supersearch). The example uses plugin version 0.1.0.
2. Open [public-search.yml](public-search.yml) and choose **Download raw file**. In **Studio**, choose **Create → Import App → From file**, select the downloaded YAML and create the workflow.
3. Open the workflow and run it with `transformer`. The search terms go to both arXiv and Algolia’s Hacker News search service. Use public keywords, up to 200 characters. The workflow runs without a model or API key.
4. Read `status` and `sources` before using `results`. Each source can contribute up to three hits. The result count reflects unique URLs, so it can be smaller than the sum of the source counts.

| Status | How to read the output |
| --- | --- |
| `ok` | Both searches completed and at least one match was found. |
| `partial` | Some matches are available. Check each source’s status to identify the gap. |
| `no_results` | Both searches completed with zero matches. |
| `unavailable` | No matches are available and at least one search had a problem. |

Results change over time. If a source repeatedly fails, check outbound access from the plugin runtime. Space runs at least three seconds apart across workers to respect arXiv’s rate limit.

## Verified run

On December 19, 2026, a fresh Dify Community Edition 1.20.0 workspace installed SuperSearch 0.1.0 from the Marketplace with signature verification enabled. Studio imported this DSL (version 0.7.0) with no warnings or missing dependencies. All three nodes completed for `transformer`. The output reported `ok` and six unique results, three each from arXiv and Hacker News. The run used zero model tokens.

[Plugin setup](../../integrations/dify/README.md) · [Privacy](../../integrations/dify/PRIVACY.md)
