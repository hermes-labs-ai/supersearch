# SuperSearch coverage review

A search returned zero results. Did every source respond? This Claude skill
reviews one or more saved SuperSearch coverage summaries. It identifies gaps
and compares runs without contacting providers or running a new search.

## Try it

Ask Claude “Use SuperSearch to review this summary. I expected hn, github
and arxiv. Which sources found no matches?”

```json
{
  "schema_version": "supersearch.coverage.v1",
  "status": "unavailable",
  "result_count": 0,
  "sources": [
    {"name": "hn", "status": "completed", "result_count": 0},
    {"name": "github", "status": "timed_out", "result_count": 0}
  ]
}
```

Only hn completed with no matches. GitHub timed out. The summary says nothing
about arxiv. Check both gaps before relying on the empty result.

For your own review, paste the coverage summary from SuperSearch and name
any sources you expected. A summary omits query text, links and snippets.
Counts alone cannot establish that a result answers your question.

## Privacy

Share only source names, statuses and counts with the format identifier.
Omit personal information and confidential material. Claude processes your
message according to your account settings. This skill adds no data collection
or storage by Hermes Labs.

[Privacy policy](https://github.com/hermes-labs-ai/supersearch/blob/distribution/claude-directory-0.13.1/docs/CLAUDE-PRIVACY.md) · [Support](https://github.com/hermes-labs-ai/supersearch/issues) · [License](LICENSE)
