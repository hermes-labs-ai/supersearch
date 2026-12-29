# Did the source answer?

In each JSON file, find `sources` and read `status` and `diagnostics` alongside
`result_count`. You can do this in a text editor without running a search.

| Saved search | What zero means | Next step |
| --- | --- | --- |
| [Python](https://hermes-labs.ai/supersearch/retrieval-coverage#python) · [Q1.serial.json](Q1.serial.json) | Hacker News (`hn`) and GitHub both `completed` with zero matches for this wording. | Try a different phrase if those sources matter. |
| [SQLite](https://hermes-labs.ai/supersearch/retrieval-coverage#sqlite) · [Q2.serial.json](Q2.serial.json) | arXiv `failed` with a connection timeout. Its coverage is unknown. | Flag that gap and retry arXiv separately if needed. |

The queries differ. Read them individually. To compare the same query,
see the [SQLite replay](https://hermes-labs-ai.github.io/supersearch/START.html).
It pairs [Q2.parallel.json](Q2.parallel.json) with Q2.serial.json under
different settings and cannot establish the cause of the timeout.

Hermes Labs recorded these searches on 18 July 2026 with SuperSearch 0.11.0
using DuckDuckGo, Hacker News, GitHub and arXiv.
[Method](../../README.md) · [Results guide](../README.md)
