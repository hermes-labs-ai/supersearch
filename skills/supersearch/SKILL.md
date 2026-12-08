---
name: supersearch
description: Look up public information, find useful sources, or search several angles of a question. SuperSearch searches web, code, community, and research sources under one deadline and reports what each source returned.
---

For an ordinary public lookup, call:

```sh
supersearch search 'your query'
```

When several formulations would help, supply each one explicitly:

```sh
supersearch batch 'first search angle' 'second search angle' --deadline 12
```

If the installed command is unavailable, run the equivalent pinned command
through `uvx`:

```sh
uvx --from hermes-supersearch==0.13.0 supersearch search 'your query'
uvx --from hermes-supersearch==0.13.0 supersearch batch 'first angle' 'second angle'
```

Choose `--sources`, `--max-per-source`, or `--deadline` when the question calls
for a different source mix, depth, or time budget. Queries are sent to public
providers. Use public terms and keep private context local.

Inspect the results and their source statuses. Open relevant primary pages
before answering or acting. For batches, inspect `queries` and their receipts
to see which angles and providers returned evidence. A failed provider or an
unsent query gives no coverage for that part of the search. An exit code of
`3` means retrieval was unavailable. Use another query or a direct source
when the evidence is thin and the question warrants it.

For code integrations, use the released
[search schema](https://raw.githubusercontent.com/hermes-labs-ai/supersearch/v0.13.0/docs/search-receipt-v1.schema.json)
and [batch schema](https://raw.githubusercontent.com/hermes-labs-ai/supersearch/v0.13.0/docs/batch-receipt-v1.schema.json).
