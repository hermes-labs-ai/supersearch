# What a partial search looks like in SuperSearch 0.12.0

On December 5, SuperSearch returned six results for the serial security.txt
lookup even though its DuckDuckGo-backed source failed. The same receipt showed
Hacker News completed with zero results and GitHub and arXiv each returned
three. The overall status was `partial`. An agent can use the available
evidence while seeing exactly which source was missing. In the parallel call
for the same query, DDG completed and the receipt contained nine results.

## Fixed query pack results

The [preregistered queries and criteria](../PREREGISTRATION.md) were unchanged.
Both runs requested DDG, Hacker News, GitHub, and arXiv, with up to three
results per source and a 12-second parallel deadline. Serial calls serve as a
comparison control and do not enforce the overall deadline. The search ran
without supplied paid search keys, a model, or reranking.

| Query | Mode | 0.11.0 status | Results / domains | Wall time (ms) | 0.12.0 status | Results / domains | Wall time (ms) |
| --- | --- | --- | ---: | ---: | --- | ---: | ---: |
| Q1 · Python migration | Parallel | ok | 6 / 3 | 8668.243 | ok | 6 / 4 | 515.232 |
| Q1 | Serial | ok | 6 / 3 | 22589.976 | ok | 6 / 4 | 3572.329 |
| Q2 · SQLite vector search | Parallel | ok | 12 / 5 | 12340.840 | ok | 11 / 4 | 1570.379 |
| Q2 | Serial | partial | 9 / 4 | 14095.422 | ok | 11 / 4 | 725.459 |
| Q3 · security.txt standard | Parallel | ok | 9 / 4 | 2509.461 | ok | 9 / 4 | 2049.780 |
| Q3 | Serial | ok | 9 / 4 | 16273.399 | partial | 6 / 2 | 4883.774 |

In July 2026, arXiv failed on Q2 serial. In December 2026, DDG failed on Q3
serial. Every other source state in both runs was `completed`. The December
parallel SQLite query returned 12 results across four sources before
deduplication and 11 after deduplication.

| 0.12.0 query | Mode | DDG | Hacker News | GitHub | arXiv | Receipt time (ms) |
| --- | --- | --- | --- | --- | --- | ---: |
| Q1 | Parallel | completed, 3 | completed, 0 | completed, 0 | completed, 3 | 399.737 |
| Q1 | Serial | completed, 3 | completed, 0 | completed, 0 | completed, 3 | 3247.054 |
| Q2 | Parallel | completed, 3 | completed, 3 | completed, 3 | completed, 3 | 1460.612 |
| Q2 | Serial | completed, 3 | completed, 3 | completed, 3 | completed, 3 | 644.917 |
| Q3 | Parallel | completed, 3 | completed, 0 | completed, 3 | completed, 3 | 1937.474 |
| Q3 | Serial | failed, 0 | completed, 0 | completed, 3 | completed, 3 | 4782.639 |

## Usefulness labels

In December, an agent independently labeled each parallel result from its
captured title and snippet against the fixed query-specific criterion. `Y`
means the result met that criterion and `N` means it did not. The SQLite
criterion includes relevant implementations, so rank 9 counted because it
identified software offering semantic retrieval within SQLite.

| Query | December rank labels | December (agent) | July ([human](../results/HUMAN-EVALUATION.md)) |
| --- | --- | ---: | ---: |
| Q1 | Y Y Y N N N | 3 / 6 | 3 / 6 |
| Q2 | Y Y Y Y Y Y Y Y Y N N | 9 / 11 | 6 / 12 |
| Q3 | Y Y Y Y Y Y N N N | 6 / 9 | 6 / 9 |
| Total | | 18 / 26 | 15 / 27 |

These are dated observations on three queries. The dependency versions can
differ, and the live network, public indexes, and DDGS cache can affect either
mode. The captures do not isolate the package version from those factors.
The results do not establish a speed or relevance improvement, general search
quality, recall, freshness, factual truth, or vendor superiority. The labels
come from different raters. A source identity identifies a retrieval route.
This run contains no agent-host integration trial.

## Rerun and inspect a receipt

From the repository root on a POSIX system with Python 3.10 or newer, run:

```sh
pack=$(mktemp -d)
python3 -m venv "$pack/venv"
"$pack/venv/bin/python" -m pip download --only-binary=:all: --no-deps \
  --dest "$pack" hermes-supersearch==0.12.0
wheel="$pack/hermes_supersearch-0.12.0-py3-none-any.whl"
"$pack/venv/bin/python" -m pip install "$wheel"
"$pack/venv/bin/python" product_evaluation/run_live_pack.py \
  --executable "$pack/venv/bin/supersearch" --wheel "$wheel" \
  --output-dir "$pack/capture" --cache-dir "$pack/cache"
"$pack/venv/bin/supersearch" receipt-coverage "$pack/capture/Q3.serial.json"
```

The last command reads a saved receipt offline. It reports the status and
deduplicated result count, plus each provider's status and count. The rerun
uses current public sources, so it may return a different mix of results
or source failures. The capture directory preserves the raw receipts and
their digests for your run.

The December run finished at `2026-12-05T13:41:50.762637Z` on macOS with
Python 3.14.7 and DDGS 9.16.1. The
[published wheel](https://pypi.org/project/hermes-supersearch/0.12.0/#files)
matched PyPI's SHA-256
`1b1c0f2d6c4ac9ad6078fe067e4f0c2c30d47e9756ee66e19a6be522c3c455b1`.
The preregistration SHA-256 was
`f87593dde8a42ab1bff30bdecb648a4ca5182f57c937cc6ec3da265fc4f7bfe8`.
The [July machine summary](../results/PUBLIC-LIVE-SUMMARY.json) records the
historical wheel and measurements.

| December receipt | SHA-256 |
| --- | --- |
| Q1 parallel | `8f67e6f3fc46686196e96d92587cfa5460f7c44b835e836162b05d72cc607a88` |
| Q1 serial | `3ab785cb52afef4e1aef3015054c7dd0cf06aec8c56e624f591f44dbdd3f933e` |
| Q2 parallel | `856774be9f18bfee0fd3ee686d842a457cf3c9276400eeeb20b030a4661e911c` |
| Q2 serial | `e9802d4c97fadc48cc7125b3ba20fb4e459beed3e4e83a886e65e67f19fa18c3` |
| Q3 parallel | `0253c465306af68d7cb74f00651cadee8002f67c04a5ec9041d5a02843240ffd` |
| Q3 serial | `b26b4aba689c6d6337021a00240c87e7a344dff33d38d459c11b4e2d07315cd1` |

The December raw receipts are retained privately. The digests let a custodian
match the retained bytes. A new live run will produce its own digests.
