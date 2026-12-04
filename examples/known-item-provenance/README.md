# Search for a known item and retain source provenance

Run a three-query example on fictional astronomy, transportation, and materials records. Two local fixture catalogs return `SearchResult` objects. Released SuperSearch 0.11.1 combines those responses, deduplicates exact URLs, and reports the contributing sources and each source’s status. The example uses `example.invalid` URLs and does not fetch them.

The example defines its own lexical ranking. It weights distinct query terms found in a title twice as much as terms found in the supplied passage. It sorts by descending score, then synthetic item key, and keeps the first three results. Each reciprocal rank is `1 / rank`, or zero when the known item is absent. The gold item key is used only after ranking.

| Fixture | Known item rank | What it shows |
| --- | --- | --- |
| Telescope exposure | 1 | The same URL from two catalogs receives one rank and retains both sources. |
| Airport delays | 2 | A title with more matching terms outranks the known record. |
| Missing comet record | Absent | Both sources completed. The receipt reports `no_results`, and the case scores zero. |

The fixture mean reciprocal rank at 3 is 0.50. This verifies the mechanics on three designed cases. It does not measure retrieval quality on an external corpus, check live source URLs, or deduplicate the same record at different URLs.

In an isolated Python environment, install the pinned package. Then run from this directory.

```sh
python -m pip install 'hermes-supersearch==0.11.1'
python -B baseline.py
python -B -m unittest -v test_baseline
```

Installing the wheel may need package index access. The example and tests run offline. They replace two private source-map functions as a fixture seam for this pinned package. Use the public `fanout_search` interface with supported sources in normal integrations. The lexical ranking and evaluation belong to the example.
