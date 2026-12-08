---
name: supersearch-public
description: Find evidence for a public research question across web search, Hacker News, and arXiv. Use one query or try several explicit search angles and report what each source returned.
---

Run through Hermes Agent's terminal tool so its usual approvals apply. Quote
each public search term as a separate shell argument. Keep private context and
credentials out of the queries. For one query:

```sh
env -u GITHUB_TOKEN uvx --from hermes-supersearch==0.13.0 supersearch search \
  'public query' --sources ddg,hn,arxiv --max-per-source 3 --deadline 12
```

For a question that benefits from two or three formulations, pass each angle
explicitly:

```sh
env -u GITHUB_TOKEN uvx --from hermes-supersearch==0.13.0 supersearch batch \
  'first public search angle' 'second public search angle' \
  --sources ddg,hn,arxiv --max-per-source 3 --deadline 12
```

Keep the version and source list in these commands. If `uvx` is unavailable,
report the missing prerequisite and link the [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/).

Read the JSON receipt, including each query's receipt in a batch. Report
providers that failed or timed out and queries that did not run. An exit
status of 3 indicates retrieval was unavailable. Open relevant primary pages
before making factual claims. Search results alone supply leads and source
coverage.
