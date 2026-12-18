# Why is a source missing from my results?

Check the source's status before you rerun the search. Two searches can return
the same nine links even if a source failed in one of them.

## Check one saved receipt offline

Use SuperSearch 0.12.0 or later. Version 0.11.1 treats `receipt-coverage` as a
live search. Run **both lines together** in a POSIX shell in the directory
containing your saved `receipt.json`. The first line checks for command support.

```sh
supersearch --help | grep -Fq 'supersearch receipt-coverage ' &&
  supersearch receipt-coverage receipt.json
```

If you get no summary, stop. Check `supersearch --version` and the
[receipt format and example](https://github.com/hermes-labs-ai/supersearch#inspect-a-search-receipt).
The summary omits queries and URLs. Keep it local if source names or counts
could reveal private information.

Find the provider in `sources`. In this fictional example the other providers
completed and returned the same nine distinct links in both runs.

| Overall status | Total links | Provider status | Provider hits | What you can conclude |
| --- | ---: | --- | ---: | --- |
| `ok` | 9 | `completed` | 0 | The provider returned no hits with these settings. |
| `partial` | 9 | `failed` | 0 | The search is incomplete. You cannot tell whether the provider had matches. |

Treat `timed_out` and `degraded` as gaps in coverage too. If the provider is
absent from `sources`, check which sources you selected. If it returned hits,
remember that provider counts are taken before duplicate URLs are combined.

## Get help

- **Bug report.** [Open a public issue](https://github.com/hermes-labs-ai/supersearch/issues/new)
  with your version, a fictional example, and the expected and observed source
  statuses. Leave out private queries, raw receipts, diagnostics and credentials.
- **Security concern.** Use the [private reporting channel](SECURITY.md).
- **Recurring workflow.** Hermes Labs offers an optional
  [paid workflow diagnosis](https://hermes-labs.ai/services#offer).
  Describe the source you rely on, what changed and the decision it affects.
  Keep private receipts out of the initial request.
