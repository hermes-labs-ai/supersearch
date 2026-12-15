# Agent integration

SuperSearch uses a framework-neutral CLI/JSON and Python boundary. Product V1
does not add LangChain, CrewAI, or MCP wrappers because they would duplicate a
contract those hosts can already call.

## CLI contract

```bash
supersearch search "<literal query>" \
  --sources ddg,hn,github,arxiv \
  --deadline 12
```

- stdout: exactly one `supersearch.search.v1` JSON document;
- stderr: source diagnostics and CLI errors;
- exit `0`: completed receipt, including `ok`, `partial`, or `no_results`;
- exit `2`: invalid request;
- exit `3`: retrieval unavailable and no result;
- no progress text or Markdown is mixed into stdout.

Agents should branch on `status` and each item in `sources` before using
`results`. A `partial` receipt is not an error to hide: pass its missing-source
state into downstream reasoning.

### Check provider coverage in a saved receipt

For a saved receipt, skip the live search. SuperSearch 0.11.1 interprets
`receipt-coverage` as a query. Check that the installed CLI supports the
offline command (0.12.0 or later) before dispatching it. In a POSIX shell:

```sh
supersearch --help | grep -Fq 'supersearch receipt-coverage ' &&
  supersearch receipt-coverage receipt.json
```

On a nonzero exit, stop and report that coverage is unavailable. Do not
retry as a live query.

Parse the `supersearch.coverage.v1` JSON on stdout. Check `sources[].status`
before comparing `sources[].result_count`. A completed provider can return zero
results, and a failed or timed-out one also has a count of zero. Per-source
counts are recorded before cross-source deduplication. The command omits query
text and retrieved results from its output and makes no network calls.

**Check for contradictory counts.** The published 0.13.2 command can exit
successfully even when a failed provider claims results. Treat such coverage
as invalid. A failed or timed-out provider must report zero hits. A degraded
provider returned some hits along with a warning. A completed provider may
return zero.

The command built from this checkout checks those rules for a single receipt
and each saved search inside a batch. If a result names providers, each must
appear once in that result and have a hit to account for it. For example,
two providers can both return one URL. One provider reporting a single hit
cannot account for two result rows. Conflicts exit 2 without a summary.

Coverage projection accepts result objects with the provider list omitted
when enough hits remain to account for them. It cannot recover missing
attributions. For full receipt validation, also check the
[search schema](search-receipt-v1.schema.json).

### Detect a lost source between runs

A scheduled search can still report `ok` if the job silently drops one provider.
Compare the two **original search receipts** before sharing a summary.
The query strings must match exactly. A batch or a `coverage.json` summary
doesn't contain the data this example needs.

From a checkout containing [compare_receipts.py](../examples/compare_receipts.py),
run this in a fresh Python 3.10+ virtual environment. The installation may
need network access. The comparison reads only the two local recordings.

```sh
python -m pip install 'hermes-supersearch==0.13.2' &&
  python examples/compare_receipts.py \
    product_evaluation/results/live-final/Q2.parallel.json \
    product_evaluation/results/live-final/Q2.serial.json
```

The first file sets the baseline. In this [recorded SQLite example](https://hermes-labs-ai.github.io/supersearch/#compare),
`lost_completion` contains `arxiv`. It returned three results in the parallel
run and failed in the serial run. The runs share nine exact URLs. The serial
run added none and lost three. A trailing slash counts as a difference.

Check `changed_settings` before interpreting a change. It compares the mode,
deadline length and whether the deadline was enforced. These recordings
differ in mode and enforcement. They cannot establish why arXiv failed.
Check result relevance separately.

To stop a CI job on lost coverage, supply your own two files in the same order.

```sh
python examples/compare_receipts.py --fail-on-loss baseline.json candidate.json
```

| Exit | Meaning |
| --- | --- |
| 0 | Comparison succeeded. Without the flag this includes losses. |
| 1 | With the flag, a previously completed provider is now missing, degraded, failed or timed out. |
| 2 | The comparison failed. Check the inputs and query match. There is no JSON report. |

Both successful comparisons and exit 1 print JSON. In `sources`, a missing
provider has a `null` entry on that side. A provider that completes with zero
matches still counts as completed. Changes in URL counts alone never fail
the check. An existing failure on both sides doesn't count as a new loss.

The script checks the fields used for comparison. It omits queries, paths,
URLs, titles, snippets and diagnostics from the report. Review provider names
and counts before sharing. Keep the original files local.

## Search several angles

`supersearch batch 'first angle' 'second angle' --deadline 12` runs up to
32 distinct queries with at most four query workers. All queries share the
deadline and use the chosen source mix and per-source cap. The Python equivalent
is `batch_search(["first angle", "second angle"], deadline_seconds=12)`.
The caller controls the public queries and decides what to do with the
evidence. Retrieval and merging use no model.

The [batch schema](batch-receipt-v1.schema.json) references the existing
[search schema](search-receipt-v1.schema.json). Register both schemas when
validating offline. Every query appears in input order. Queries that complete
include their normal search receipt, even if some providers failed. Batch
statuses `failed`, `timed_out`, and `not_started` identify queries without a
receipt. The CLI exit codes match single-query search.

The top-level list merges exact URLs using reciprocal rank fusion across
queries, with ties following first appearance in input order. Every observation
records its query ID, rank, and source list. Repeated sightings indicate
retrieval overlap. Open the underlying pages to evaluate independence and
authority.

Plain-text arXiv searches retain quoted phrases and join content terms across
fields. Supply arXiv field prefixes such as `ti:` for Boolean queries.
arXiv requests are serialized and spaced within the process. If the remaining
deadline cannot accommodate the next request, the source reports a coverage
gap. Coordinate arXiv access across processes and machines when running
multiple batches. See the [arXiv API terms](https://info.arxiv.org/help/api/tou.html#rate-limits).

## Minimal host prompt

```text
Run this command exactly and parse its JSON stdout:

supersearch search "RFC 9116 security.txt well-known path" --deadline 12

Report one relevant URL and all sources marked failed or timed_out. Treat the
output as source discovery, not an answer or factual certification.
```

## Python contract

```python
from supersearch import fanout_search

receipt = fanout_search("query", deadline_seconds=12)
if receipt["status"] == "unavailable":
    raise RuntimeError(receipt["sources"])
```

The public dictionary is JSON-serializable. Lower-level `SearchResult` objects
remain available to Python callers that need extension hooks.

## Re-entry and failure

The command is stateless except for the DDGS query cache. If a host is
interrupted, rerun the same command. A second run can differ because indexes,
network availability, and caching change; preserve `retrieved_at` and the full
receipt when reproducibility matters.

Do not automatically retry a `failed` source indefinitely. Prefer one bounded
retry or continue with an explicitly partial receipt.

